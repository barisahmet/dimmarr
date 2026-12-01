# ffmpeg with NVIDIA (CUDA/NVDEC), VAAPI and QSV support; amd64 and arm64
FROM linuxserver/ffmpeg:9.0.2-cli-ls91

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 tzdata \
 && rm -rf /var/lib/apt/lists/*

COPY dimmarr /app/dimmarr
RUN python3 -m compileall -q /app/dimmarr
WORKDIR /app

EXPOSE 7979
VOLUME /config
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s \
  CMD python3 -c "import json,os,urllib.request;c=json.load(open('/config/config.json'));urllib.request.urlopen('http://127.0.0.1:%s%s/api/v1/ping'%(os.environ.get('DIMMARR_PORT') or c.get('port',7979),c.get('urlBase','')),timeout=5)" || exit 1
ENTRYPOINT ["python3", "-u", "-m", "dimmarr"]
