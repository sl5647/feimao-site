FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai HOST=0.0.0.0 PORT=8777

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/data

EXPOSE 8777

CMD ["gunicorn","--workers","2","--threads","4","--timeout","180","--access-logfile","-","--bind","0.0.0.0:8777","app:app"]
