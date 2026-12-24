# The screens

React + TypeScript: the agent panel (`index.html`, served at `/scp/app/`) and the support portal (`client.html`), both
on the Django backend's `/api/v1`.

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173/scp/app/ ; /api is proxied to BACKEND_URL (default http://127.0.0.1:8000)
npm run build      # writes dist/; Dockerfile.web does this for the web container
```
