FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir numpy numba streamlit pandas

COPY . .

CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0"]
