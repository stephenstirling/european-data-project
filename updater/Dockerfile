FROM alpine:3.20
RUN apk add --no-cache git rsync curl ca-certificates
COPY update.sh /usr/local/bin/update.sh
RUN chmod 755 /usr/local/bin/update.sh
ENTRYPOINT ["/usr/local/bin/update.sh"]
