from datetime import datetime, timezone
from html import escape
import threading
import time

import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

app = FastAPI(title="Kashi BTC Trading Bot")

# Safety settings
AUTO_TRADING = False
MAX_TRADE = 5
DAILY_LOSS_LIMIT = 15

# Kalshi settings
KALSHI_URL = (
    "https://external-api-read.kalshi.com"
    "/trade-api/v2/markets"
)

SERIES = "KXBTC15M"

# Cache settings
CACHE_SECONDS = 60
RETRY_SECONDS = 120

cache_lock = threading.Lock()

market_cache = {
    "data": None,
    "updated": 0,
    "retry_after": 0
}


def get_kalshi_data():
    now = time.monotonic()

    with cache_lock:

        # Reuse recent data
        if (
            market_cache["data"] is not None
            and now - market_cache["updated"] < CACHE_SECONDS
        ):
            return market_cache["data"]

        # Respect cooldown after errors
        if now < market_cache["retry_after"]:
            return {
                "connected": False,
                "status": "Cooling down",
                "retry_in_seconds": round(
                    market_cache["retry_after"] - now
                ),
                "auto_trading": False
            }

        try:
            response = requests.get(
                KALSHI_URL,
                params={
                    "series_ticker": SERIES,
                    "status": "open",
                    "limit": 100
                },
                timeout=10
            )

            if response.status_code == 429:
                market_cache["retry_after"] = (
                    time.monotonic() + RETRY_SECONDS
                )

                return {
                    "connected": False,
                    "status": "Kalshi rate limit reached",
                    "retry_in_seconds": RETRY_SECONDS,
                    "auto_trading": False
                }

            response.raise_for_status()

            markets = response.json().get("markets", [])

            current_time = datetime.now(timezone.utc)
            active_markets = []

            for market in markets:
                if market.get("status") != "active":
                    continue

                try:
                    open_time = datetime.fromisoformat(
                        market["open_time"].replace(
                            "Z", "+00:00"
                        )
                    )

                    close_time = datetime.fromisoformat(
                        market["close_time"].replace(
                            "Z", "+00:00"
                        )
                    )

                    if open_time <= current_time < close_time:
                        active_markets.append(market)

                except (KeyError, TypeError, ValueError):
                    continue

            if active_markets:
                market = min(
                    active_markets,
                    key=lambda item: item["close_time"]
                )

                data = {
                    "connected": True,
                    "market_active": True,
                    "ticker": market.get("ticker"),
                    "title": market.get("title"),
                    "target_price": market.get("floor_strike"),
                    "yes_ask": market.get("yes_ask_dollars"),
                    "no_ask": market.get("no_ask_dollars"),
                    "close_time": market.get("close_time"),
                    "signal": "WAIT",
                    "auto_trading": False
                }

            else:
                data = {
                    "connected": True,
                    "market_active": False,
                    "message": "No active BTC 15-minute market",
                    "signal": "WAIT",
                    "auto_trading": False
                }

            market_cache["data"] = data
            market_cache["updated"] = time.monotonic()
            market_cache["retry_after"] = 0

            return data

        except (requests.RequestException, ValueError) as error:
            market_cache["retry_after"] = (
                time.monotonic() + RETRY_SECONDS
            )

            return {
                "connected": False,
                "status": "Market data unavailable",
                "error": str(error),
                "auto_trading": False
            }


@app.get("/api/kalshi")
def kalshi_market():
    return get_kalshi_data()


@app.get("/api/status")
def status():
    return {
        "bot": "Kashi BTC Trading Bot",
        "mode": "paper",
        "auto_trading": AUTO_TRADING,
        "max_trade": MAX_TRADE,
        "daily_loss_limit": DAILY_LOSS_LIMIT,
        "market_endpoint": "/api/kalshi"
    }


@app.get("/", response_class=HTMLResponse)
def dashboard():

    data = get_kalshi_data()

    updated = datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )

    def safe(value):
        if value is None:
            return "N/A"
        return escape(str(value))

    connected = data.get("connected", False)
    active = data.get("market_active", False)

    if connected and active:
        connection = "CONNECTED"
        ticker = safe(data.get("ticker"))
        target = safe(data.get("target_price"))
        yes_price = safe(data.get("yes_ask"))
        no_price = safe(data.get("no_ask"))
        close_time = safe(data.get("close_time"))
        message = "Kalshi market data available"

    else:
        connection = (
            "CONNECTED - NO ACTIVE MARKET"
            if connected
            else "UNAVAILABLE"
        )

        ticker = "N/A"
        target = "N/A"
        yes_price = "N/A"
        no_price = "N/A"
        close_time = "N/A"

        message = safe(
            data.get(
                "message",
                data.get(
                    "status",
                    "Waiting for market data"
                )
            )
        )

    return f"""
    <!DOCTYPE html>
    <html lang="en">

    <head>
        <meta charset="UTF-8">

        <meta name="viewport"
              content="width=device-width, initial-scale=1">

        <meta http-equiv="refresh" content="60">

        <title>Kashi BTC Trading Bot</title>

        <style>
            body {{
                background: #101827;
                color: white;
                font-family: Arial, sans-serif;
                padding: 20px;
                max-width: 650px;
                margin: auto;
            }}

            h1 {{
                color: #00e6a8;
            }}

            .card {{
                background: #1c2940;
                padding: 20px;
                border-radius: 12px;
                margin-bottom: 15px;
            }}

            .green {{
                color: #00e6a8;
            }}

            .yellow {{
                color: #ffcc66;
            }}

            .price {{
                font-size: 26px;
                font-weight: bold;
            }}

            small {{
                color: #aeb9ca;
            }}
        </style>
    </head>

    <body>

        <h1>KASHI BTC 15-MINUTE BOT</h1>

        <div class="card">
            <h2>Bot Status</h2>

            <p class="green">Dashboard Online</p>

            <p>Mode: Paper Trading</p>

            <p class="yellow">Auto Trading: OFF</p>
        </div>

        <div class="card">
            <h2>Kalshi Connection</h2>

            <p>Status: {connection}</p>

            <p>{message}</p>

            <p>Market: BTC 15-Minute</p>

            <p>Ticker: {ticker}</p>
        </div>

        <div class="card">
            <h2>BTC Market Prices</h2>

            <p>BTC Target Price:</p>

            <p class="price">${target}</p>

            <p>YES (UP) Ask:</p>

            <p class="price green">${yes_price}</p>

            <p>NO (DOWN) Ask:</p>

            <p class="price yellow">${no_price}</p>

            <small>
                Contract prices exclude fees.
                Data may be cached for up to 60 seconds.
            </small>
        </div>

        <div class="card">
            <h2>Market Closing Time</h2>

            <p>{close_time}</p>

            <small>UTC timezone</small>
        </div>

        <div class="card">
            <h2>Trading Signal</h2>

            <h1 class="yellow">WAIT</h1>

            <p>
                Trading strategy not configured.
                No trade recommendation available.
            </p>
        </div>

        <div class="card">
            <h2>Risk Management</h2>

            <p>Maximum Trade: ${MAX_TRADE}</p>

            <p>Daily Loss Limit: ${DAILY_LOSS_LIMIT}</p>

            <p>Real-Money Trading: DISABLED</p>
        </div>

        <div class="card">
            <h2>Trading Performance</h2>

            <p>Trades: 0</p>

            <p>Profit/Loss: Not Available</p>
        </div>

        <p>
            <small>
                Updated: {updated}
                <br>
                Refreshes every 60 seconds.
                <br>
                Market monitoring only.
            </small>
        </p>

    </body>
    </html>
    """
