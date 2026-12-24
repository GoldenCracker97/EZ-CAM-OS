# The box's own versions of what the tests use (Debian 13: Python, FFmpeg), and Firefox.
FROM debian:trixie
COPY extra-ca/ /tmp/extra-ca/
RUN set -e; \
    if ls /tmp/extra-ca/*.crt >/dev/null 2>&1; then \
      cat /tmp/extra-ca/*.crt > /tmp/extra-ca.pem; \
      echo 'Acquire::https::CaInfo "/tmp/extra-ca.pem";' > /etc/apt/apt.conf.d/99extra-ca; \
      sed -i 's|http://|https://|g' /etc/apt/sources.list.d/debian.sources; \
    fi; \
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 python3-flask python3-pytest ffmpeg firefox-esr openssl openssh-client git iproute2 python3-zmq; \
    rm -rf /var/lib/apt/lists/* /tmp/extra-ca /tmp/extra-ca.pem /etc/apt/apt.conf.d/99extra-ca
# Safari's engine, with a remote control (webkit.py)
COPY extra-ca/ /tmp/extra-ca/
RUN set -e; \
    if ls /tmp/extra-ca/*.crt >/dev/null 2>&1; then \
      cat /tmp/extra-ca/*.crt > /tmp/extra-ca.pem; \
      echo 'Acquire::https::CaInfo "/tmp/extra-ca.pem";' > /etc/apt/apt.conf.d/99extra-ca; \
    fi; \
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends webkit2gtk-driver xvfb fonts-dejavu-core; \
    rm -rf /var/lib/apt/lists/* /tmp/extra-ca /tmp/extra-ca.pem /etc/apt/apt.conf.d/99extra-ca
