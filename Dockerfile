FROM python:3.12-slim
WORKDIR /app
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.lock requirements-team.txt /app/
RUN python -m pip install --no-cache-dir -r requirements-team.txt && python -m pip check
COPY vpass /app/vpass
COPY tests /app/tests
COPY team /app/team
COPY catalog/README.md /app/catalog/README.md
RUN useradd -m vpass
USER vpass
CMD ["python","-m","vpass.cli","doctor","--mode","demo"]
