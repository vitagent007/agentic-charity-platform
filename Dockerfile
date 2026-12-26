FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY agentic_charity ./agentic_charity
RUN pip install --no-cache-dir ".[postgres,chain,claude]" \
 && useradd --create-home app && mkdir /data && chown app /data
USER app
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "agentic_charity.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
