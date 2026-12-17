FROM python:3.13-alpine
WORKDIR /app
COPY src/ ./
ENV PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
# the Spotify login, if someone logs in on the page
RUN mkdir /data && chown nobody /data
VOLUME /data
USER nobody
CMD ["python", "app.py"]
