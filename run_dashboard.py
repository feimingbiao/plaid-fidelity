"""Start the local dashboard; no Plaid requests until Fetch from Plaid is clicked."""
import uvicorn

if __name__ == '__main__':
    uvicorn.run('portfolio.app:app', host='127.0.0.1', port=8000)
