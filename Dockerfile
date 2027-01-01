FROM python:3.12-slim
WORKDIR /app
RUN useradd --uid 10001 --create-home app && mkdir /data && chown app:app /data
COPY servicepulse servicepulse
USER app
ENTRYPOINT ["python", "-m", "servicepulse"]
