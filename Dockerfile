FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

COPY app.py schema.sql seed.py weibo.py parse.py vision.py llm.py backfill_uids.py import_songs.py probe_weibo.py ./
COPY find_sources.py probe_ievent.py import_2026.py ievent.py sync_ievent.py ./
COPY static ./static

RUN mkdir -p /app/data/photos /app/data/posters

EXPOSE 8770

CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "8770"]
