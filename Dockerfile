FROM python:3.13-slim
WORKDIR /app
COPY app.py index.html sources.json ./
RUN useradd --system --uid 10001 actu && mkdir /data && chown actu /data
USER actu
ENV ACTUMONDE_DATA=/data PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/', timeout=4)"
CMD ["python", "app.py", "--host", "0.0.0.0"]
