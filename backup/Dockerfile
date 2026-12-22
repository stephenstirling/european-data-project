# Uses the postgres image purely for a version-matched pg_dump — dumping with
# an older client than the server will fail, so this must track the db image
# version in docker-compose.yml.
FROM postgres:16-alpine

COPY backup.sh /usr/local/bin/backup.sh
RUN chmod +x /usr/local/bin/backup.sh

CMD ["/usr/local/bin/backup.sh"]
