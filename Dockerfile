FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY agent.py operations.py provider.py server.py benchmark.py benchmark-results.json ./
COPY static ./static
USER 65534:65534
ENV PORT=8000 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
CMD ["python","server.py"]
