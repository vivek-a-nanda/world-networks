# Recipe for the World Networks image.
# Build:  podman build -t world-networks:0.1 .

# 1. Start from a small Linux system that already has Python 3.12.
FROM docker.io/library/python:3.12-slim

# 2. Settings, read by Python and by worldnet/config.py.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data

# 3. Work inside this folder of the image from here on.
WORKDIR /app

# 4. Install the packages. Done before copying the code, so that changing
#    the code does not mean installing every package again.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 5. Copy our code.
COPY worldnet/ worldnet/

# 6. An empty folder for the data, which is supplied when the container runs.
#    Group 0 may write to it because OpenShift runs containers under a random
#    user id that always belongs to group 0.
RUN mkdir /data && chgrp 0 /data && chmod g=u /data

# 7. Run as an ordinary user, not as the all-powerful root.
USER 1001

# 8. The port the app listens on (documentation; -p opens it).
EXPOSE 8000

# 9. What to run when a container starts. 0.0.0.0 = accept connections from
#    outside the container; 127.0.0.1 would only be reachable from inside it.
CMD ["uvicorn", "worldnet.web.main:app", "--host", "0.0.0.0", "--port", "8000"]
