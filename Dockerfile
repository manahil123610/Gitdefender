FROM python:3.12-slim

ENV HOME=/home/user \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TMPDIR=/tmp \
    TEMP=/tmp \
    TMP=/tmp \
    GITDEFENDER_CACHE_DIR=/tmp/gitdefender-cache

RUN groupadd --gid 1000 user \
    && useradd --uid 1000 --gid 1000 --create-home --home-dir /home/user --shell /bin/bash user \
    && mkdir -p /home/user/app /tmp/gitdefender-cache \
    && chown -R user:user /home/user /tmp/gitdefender-cache

WORKDIR /home/user/app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user . .

USER user

EXPOSE 7860

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "7860"]
