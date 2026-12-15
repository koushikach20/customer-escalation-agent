FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt requirements-cpu.txt ./
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu -r requirements-cpu.txt \
    && python -m pip install --no-cache-dir -c requirements-cpu.txt -r requirements.txt
RUN groupadd --gid 10001 resolver \
    && useradd --uid 10001 --gid 10001 --create-home resolver \
    && install -d -o resolver -g resolver /data/api/state /data/enterprise/state /data/retrieval/state
COPY core core
COPY domain domain
COPY agent agent
COPY evaluation/__init__.py evaluation/policy_worker.py evaluation/
COPY service service
COPY tools/container_startup.py tools/container_startup.py
USER resolver
CMD ["python", "-m", "uvicorn", "service.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--lifespan", "on"]
