FROM python:3.12-slim-bookworm
COPY tool.py /opt/agentbox/tool.py
RUN chmod 0555 /opt/agentbox /opt/agentbox/tool.py && mkdir /workspace
WORKDIR /workspace
