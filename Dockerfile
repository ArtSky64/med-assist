FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY medassist ./medassist
COPY app/ai/prompts ./app/ai/prompts
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "medassist.main:app", "--host", "0.0.0.0", "--port", "8000"]
