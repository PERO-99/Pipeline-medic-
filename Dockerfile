FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY agent.py operations.py lab.py engine.py provider.py server.py ./
COPY static ./static
USER 65534:65534
ENV PORT=8000 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
CMD ["python","server.py"]
