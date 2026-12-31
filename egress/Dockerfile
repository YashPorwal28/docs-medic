FROM python:3.12-slim
COPY proxy.py /app/proxy.py
USER 65534:65534
EXPOSE 3128
CMD ["python", "-I", "-u", "/app/proxy.py"]
