# DevOnboard Demo

- **Live Deployment:** [https://devonboard-eta.vercel.app](https://devonboard-eta.vercel.app)
- **API Documentation:** [https://devonboard-eta.vercel.app/docs](https://devonboard-eta.vercel.app/docs)
- **Video Walkthrough (Local Prototype):** [Watch DevOnboard Demo](https://drive.google.com/file/d/18dg1k_5UtvRRbaTxV2LjhDpNjN-rtYt2/view?usp=drivesdk)

## Demo Flow

1. Open [https://devonboard-eta.vercel.app](https://devonboard-eta.vercel.app) (or start the frontend locally).
2. Enter any public GitHub repository URL (for example, `https://github.com/pallets/flask`).
3. Wait while DevOnboard inspects the repository tree and manifests, checks the commit-SHA cache, and generates documentation via OpenRouter (`openrouter/free`).
4. Review the generated `README.md`, `SETUP.md`, `ARCHITECTURE.md`, `setup.sh`, `setup.ps1`, and conditional `docker-compose.yml` tabs, or download the complete package as a `.zip` file.
5. Visit **Dashboard** to reopen repositories analyzed in your current browser session.
