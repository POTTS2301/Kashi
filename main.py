Kashi
/main.py
POTTS2301
POTTS2301
Create FastAPI app for Kashi BTC Trading Bot
1e6de29
 · 
9 minutes ago
71 lines (54 loc) · 1.38 KB
Kashi
/main.py

Code

Blame
from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

app = FastAPI(title="Kashi BTC Trading Bot")

@app.get("/", response_class=HTMLResponse)
def dashboard():
    now = datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )

    return f"""
    <html>
    <head>
        <meta name="viewport"
              content="width=device-width, initial-scale=1">
        <title>Kashi BTC Bot</title>
    </head>

    <body style="
        background:#101827;
        color:white;
        font-family:Arial;
        padding:20px;
    ">

        <h1 style="color:#00e6a8;">
            KASHI BTC 15-MINUTE BOT
        </h1>

        <h2>Dashboard Online</h2>

        <p>Mode: Paper Trading</p>
        <p>Auto Trading: OFF</p>

        <hr>

        <h2>Kalshi Market</h2>
        <p>BTC 15-Minute</p>
        <p>Market Feed: Not Connected</p>

        <hr>

        <h2>Trading Signal</h2>
        <h2>WAIT</h2>

        <hr>

        <h2>Risk Management</h2>
        <p>Maximum Trade: $5</p>
        <p>Daily Loss Limit: $15</p>

        <hr>

        <p>Updated: {now}</p>

    </body>
    </html>
    """

@app.get("/api/status")
def status():
    return {
        "bot": "Kashi BTC Bot",
        "mode": "paper",
        "auto_trading": False,
        "max_trade": 5,
        "daily_loss_limit": 15,
        "kalshi_connected": False
    }

import requests

@app.get("/api/kalshi")
def kalshi_market():
    try:
        response = requests.get(
            "https://external-api-read.kalshi.com/trade-api/v2/markets",
            params={
                "series_ticker": "KXBTC15M",
                "status": "open",
                "limit": 100
            },
            timeout=10
        )

        response.raise_for_status()

        markets = response.json().get("markets", [])

        return {
            "connected": True,
            "market_count": len(markets),
            "markets": [
                {
                    "ticker": market.get("ticker"),
                    "title": market.get("title"),
                    "yes_ask": market.get("yes_ask_dollars"),
                    "no_ask": market.get("no_ask_dollars"),
                    "target_price": market.get("floor_strike"),
                    "close_time": market.get("close_time")
                }
                for market in markets
            ],
            "auto_trading": False
        }

    except requests.RequestException as error:
        return {
            "connected": False,
            "error": str(error),
            "auto_trading": False
        }
