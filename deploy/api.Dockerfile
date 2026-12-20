FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY __init__.py __main__.py server.py ./backend/
USER 10001:10001
ENTRYPOINT ["python", "-m", "backend"]
