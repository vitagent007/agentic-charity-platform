"""Public anchoring through Ethereum Attestation Service (EAS) on any EVM network.

Only the entry hash, project id, entry type and a link go on-chain. The readable
record stays in the public feed, and the hash proves it was not altered.
"""
from sqlalchemy import select

from .models import LedgerEntry

SCHEMA = "bytes32 entryHash,bytes32 projectId,string entryType,string uri"
ZERO_ADDRESS = "0x" + "0" * 40
ZERO_32 = b"\0" * 32

EAS_ABI = [
    {"type": "function", "name": "attest", "stateMutability": "payable",
     "inputs": [{"name": "request", "type": "tuple", "components": [
         {"name": "schema", "type": "bytes32"},
         {"name": "data", "type": "tuple", "components": [
             {"name": "recipient", "type": "address"}, {"name": "expirationTime", "type": "uint64"},
             {"name": "revocable", "type": "bool"}, {"name": "refUID", "type": "bytes32"},
             {"name": "data", "type": "bytes"}, {"name": "value", "type": "uint256"}]}]}],
     "outputs": [{"name": "", "type": "bytes32"}]},
    {"type": "event", "name": "Attested", "anonymous": False, "inputs": [
        {"name": "recipient", "type": "address", "indexed": True},
        {"name": "attester", "type": "address", "indexed": True},
        {"name": "uid", "type": "bytes32", "indexed": False},
        {"name": "schema", "type": "bytes32", "indexed": True}]},
]
REGISTRY_ABI = [
    {"type": "function", "name": "register", "stateMutability": "nonpayable",
     "inputs": [{"name": "schema", "type": "string"}, {"name": "resolver", "type": "address"},
                {"name": "revocable", "type": "bool"}], "outputs": [{"name": "", "type": "bytes32"}]},
    {"type": "function", "name": "getSchema", "stateMutability": "view",
     "inputs": [{"name": "uid", "type": "bytes32"}],
     "outputs": [{"name": "", "type": "tuple", "components": [
         {"name": "uid", "type": "bytes32"}, {"name": "resolver", "type": "address"},
         {"name": "revocable", "type": "bool"}, {"name": "schema", "type": "string"}]}]},
]


class EASAnchor:
    def __init__(self, settings, w3=None):
        from web3 import Web3  # optional dependency: pip install agentic-charity[chain]

        self.settings = settings
        self.w3 = w3 or Web3(Web3.HTTPProvider(settings.chain_rpc))
        if self.w3.eth.chain_id != settings.chain_id:
            raise RuntimeError(f"The RPC serves chain {self.w3.eth.chain_id}, expected {settings.chain_id}")
        self.account = self.w3.eth.account.from_key(settings.chain_private_key)
        self.eas = self.w3.eth.contract(Web3.to_checksum_address(settings.eas_address), abi=EAS_ABI)
        self.registry = self.w3.eth.contract(Web3.to_checksum_address(settings.eas_schema_registry), abi=REGISTRY_ABI)
        self.schema_uid = Web3.solidity_keccak(["string", "address", "bool"], [SCHEMA, ZERO_ADDRESS, False])

    def _sign(self, call) -> tuple[str, str]:
        tx = call.build_transaction({
            "from": self.account.address, "chainId": self.settings.chain_id,
            "nonce": self.w3.eth.get_transaction_count(self.account.address, "pending")})
        signed = self.account.sign_transaction(tx)
        return signed.raw_transaction.to_0x_hex(), signed.hash.to_0x_hex()

    def _send(self, raw: str, tx_hash: str):
        from web3.exceptions import TransactionNotFound

        try:
            self.w3.eth.get_transaction(tx_hash)  # already broadcast by an earlier attempt
        except TransactionNotFound:
            self.w3.eth.send_raw_transaction(raw)
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
        if receipt["status"] != 1:
            raise RuntimeError(f"Transaction {tx_hash} was reverted")
        return receipt

    def ensure_schema(self) -> str:
        if self.registry.functions.getSchema(self.schema_uid).call()[0] == ZERO_32:
            self._send(*self._sign(self.registry.functions.register(SCHEMA, ZERO_ADDRESS, False)))
        return self.schema_uid.to_0x_hex()

    def anchor(self, db, entry: LedgerEntry) -> None:
        if entry.attestation_uid:
            return
        if not entry.raw_tx:
            data = self.w3.codec.encode(
                ["bytes32", "bytes32", "string", "string"],
                [bytes.fromhex(entry.hash), bytes.fromhex(entry.project_id), entry.type,
                 f"{self.settings.base_url.rstrip('/')}/registry/{entry.project_id}"])
            entry.raw_tx, entry.tx_hash = self._sign(self.eas.functions.attest(
                (self.schema_uid, (ZERO_ADDRESS, 0, False, ZERO_32, data, 0))))
            db.commit()
        receipt = self._send(entry.raw_tx, entry.tx_hash)
        logs = [log for log in receipt["logs"] if log["address"] == self.eas.address]
        uid = self.eas.events.Attested().process_log(logs[0])["args"]["uid"]
        entry.attestation_uid = "0x" + bytes(uid).hex()
        db.commit()


def anchor_pending(db, anchor: EASAnchor) -> int:
    anchor.ensure_schema()
    pending = list(db.scalars(select(LedgerEntry).where(
        LedgerEntry.attestation_uid.is_(None)).order_by(LedgerEntry.seq)))
    for entry in pending:
        anchor.anchor(db, entry)
    return len(pending)
