FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "pandas>=3.0" "numpy>=2.2" "pyarrow>=23" "fastapi>=0.135" "uvicorn>=0.40" "jinja2>=3.1"
COPY run_app.py ./
COPY src ./src
# ./outputs (database + JSON logs) is mounted at run time, see docker-compose.yml
CMD ["python", "run_app.py", "--host", "0.0.0.0", "--allow-host", "met.purya.dev"]
