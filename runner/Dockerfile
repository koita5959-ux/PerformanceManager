FROM mcr.microsoft.com/playwright/python:v1.58.0-noble
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 TZ=Asia/Tokyo LANG=C.UTF-8 PM_DATA=/tmp/performance-manager
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY manager /app/manager
COPY runner /app/runner
USER 10001:10001
CMD ["python", "-m", "runner.api"]
