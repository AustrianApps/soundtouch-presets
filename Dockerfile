# go-librespot is what logs in to Spotify for the Spotify presets (src/librespot.py). It is built
# here because its published images do not cover arm/v7, and so that it fits this image's libraries.
FROM python:3.13-alpine AS librespot
ARG GO_LIBRESPOT=v0.10.8
RUN apk add --no-cache go git gcc musl-dev alsa-lib-dev libogg-dev libvorbis-dev flac-dev mpg123-dev
RUN git clone --depth 1 --branch "$GO_LIBRESPOT" https://github.com/devgianlu/go-librespot /src \
    && cd /src && CGO_ENABLED=1 go build -o /go-librespot ./cmd/daemon

FROM python:3.13-alpine
RUN apk add --no-cache alsa-lib libogg libvorbis flac-libs mpg123-libs
COPY --from=librespot /go-librespot /usr/local/bin/go-librespot
WORKDIR /app
COPY src/ ./
ENV PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
# the Spotify login, if someone logs in on the page
RUN mkdir /data && chown nobody /data
VOLUME /data
USER nobody
CMD ["python", "app.py"]
