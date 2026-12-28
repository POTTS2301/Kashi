from datetime import datetime, timezone
from html import escape
from threading import Lock
import os
import base64
import time
import requests

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

app = FastAPI(title="Kashi BTC 15-Minute Trading Bot")

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

AUTO_TRADING = False
PAPER_MODE = True

MAX_TRADE_USD = 5.00
DAILY_LOSS_LIMIT_USD = 15.00

ENTRY_WINDOW_SECONDS = 600
MARKET_DURATION_SECONDS = 900

PROFIT_ALERT_PERCENT = 15
TAKE_PROFIT_PERCENT = 25
LOSS_WARNING_PERCENT = -15

EXIT_REVIEW_SECONDS = 90
FINAL_WARNING_SECONDS = 30

CACHE_SECONDS = 20
ERROR_COOLDOWN_SECONDS = 120

KALSHI_URL = (
    "https://external-api-read.kalshi.com"
    "/trade-api/v2/markets"
)

SERIES = "KXBTC15M"

cache_lock = Lock()

market_cache = {
    "data": None,
    "updated": 0,
    "retry_after": 0
}


# --------------------------------------------------
# TIME HELPERS
# --------------------------------------------------

def utc_now():
    return datetime.now(timezone.utc)


def parse_time(value):
    if not value:
        return None

    try:
        return datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
    except (ValueError, TypeError):
        return None


# --------------------------------------------------
# KALSHI MARKET DATA
# --------------------------------------------------

def get_kalshi_data():

    now = time.monotonic()

    with cache_lock:

        cached = market_cache["data"]

        # Return recent cached information.
        if (
            cached is not None
            and now - market_cache["updated"] < CACHE_SECONDS
        ):
            return cached

        # Prevent repeated requests during cooldown.
        if now < market_cache["retry_after"]:

            return {
                "connected": False,
                "market_active": False,
                "status": "API cooldown",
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

                retry_header = response.headers.get(
                    "Retry-After"
                )

                try:
                    retry_seconds = max(
                        ERROR_COOLDOWN_SECONDS,
                        int(retry_header)
                    )
                except (ValueError, TypeError):
                    retry_seconds = ERROR_COOLDOWN_SECONDS

                market_cache["retry_after"] = (
                    time.monotonic() + retry_seconds
                )

                return {
                    "connected": False,
                    "market_active": False,
                    "status": "Kalshi rate limited",
                    "retry_in_seconds": retry_seconds,
                    "auto_trading": False
                }

            response.raise_for_status()

            markets = response.json().get(
                "markets", []
            )

            current_time = utc_now()

            active_markets = []

            for market in markets:

                if market.get("status") != "active":
                    continue

                open_time = parse_time(
                    market.get("open_time")
                )

                close_time = parse_time(
                    market.get("close_time")
                )

                if not open_time or not close_time:
                    continue

                if open_time <= current_time < close_time:
                    active_markets.append(market)

            if not active_markets:

                data = {
                    "connected": True,
                    "market_active": False,
                    "status": "No active BTC market",
                    "signal": "WAIT",
                    "auto_trading": False
                }

            else:

                market = min(
                    active_markets,
                    key=lambda item: item["close_time"]
                )

                open_time = parse_time(
                    market["open_time"]
                )

                close_time = parse_time(
                    market["close_time"]
                )

                elapsed = max(
                    0,
                    (current_time - open_time).total_seconds()
                )

                remaining = max(
                    0,
                    (close_time - current_time).total_seconds()
                )

                entry_allowed = (
                    elapsed < ENTRY_WINDOW_SECONDS
                    and remaining > 0
                )

                data = {
                    "connected": True,
                    "market_active": True,
                    "ticker": market.get("ticker"),
                    "title": market.get("title"),
                    "target_price": market.get(
                        "floor_strike"
                    ),
                    "yes_bid": market.get(
                        "yes_bid_dollars"
                    ),
                    "yes_ask": market.get(
                        "yes_ask_dollars"
                    ),
                    "no_bid": market.get(
                        "no_bid_dollars"
                    ),
                    "no_ask": market.get(
                        "no_ask_dollars"
                    ),
                    "open_time": market.get(
                        "open_time"
                    ),
                    "close_time": market.get(
                        "close_time"
                    ),
                    "seconds_remaining": round(
                        remaining
                    ),
                    "entry_allowed": entry_allowed,
                    "signal": "WAIT",
                    "signal_reason": (
                        "Reference-price prediction model "
                        "not configured"
                    ),
                    "auto_trading": False
                }

            data["fetched_at"] = (
                utc_now().isoformat()
            )

            market_cache["data"] = data

            market_cache["updated"] = (
                time.monotonic()
            )

            market_cache["retry_after"] = 0

            return data

        except (requests.RequestException, ValueError) as error:

            market_cache["retry_after"] = (
                time.monotonic()
                + ERROR_COOLDOWN_SECONDS
            )

            return {
                "connected": False,
                "market_active": False,
                "status": "Market data unavailable",
                "error": str(error),
                "auto_trading": False
            }


# --------------------------------------------------
# API ENDPOINTS
# --------------------------------------------------

@app.get("/api/kalshi")
def kalshi_market():
    return get_kalshi_data()


@app.get("/api/status")
def status():

    return {
        "bot": "Kashi BTC 15-Minute Bot",
        "mode": "paper",
        "auto_trading": False,
        "max_trade_usd": MAX_TRADE_USD,
        "daily_loss_limit_usd": DAILY_LOSS_LIMIT_USD,
        "entry_window_seconds": ENTRY_WINDOW_SECONDS,
        "strategy_enabled": False,
        "paper_position_storage": "browser"
    }


@app.get("/healthz")
def health():
    return {"status": "ok"}


# --------------------------------------------------
# DASHBOARD
# --------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def dashboard():

    return HTMLResponse("""
<!DOCTYPE html>
<html lang="en">

<head>

<meta charset="UTF-8">

<meta name="viewport"
content="width=device-width, initial-scale=1">

<title>Kashi BTC Trading Bot</title>

<style>

body {
    background: #101827;
    color: white;
    font-family: Arial, sans-serif;
    padding: 18px;
    max-width: 700px;
    margin: auto;
}

h1 {
    color: #00e6a8;
}

.card {
    background: #1c2940;
    padding: 20px;
    border-radius: 12px;
    margin-bottom: 15px;
}

.green {
    color: #00e6a8;
}

.yellow {
    color: #ffcc66;
}

.red {
    color: #ff7777;
}

.big {
    font-size: 30px;
    font-weight: bold;
}

.row {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    margin: 12px 0;
}

input, select {
    background: #101827;
    color: white;
    padding: 10px;
    border: 1px solid #526078;
    border-radius: 6px;
    max-width: 100%;
}

button {
    background: #00e6a8;
    color: #101827;
    padding: 12px;
    border: none;
    border-radius: 8px;
    font-weight: bold;
    margin-top: 10px;
    cursor: pointer;
}

button.secondary {
    background: #526078;
    color: white;
}

small {
    color: #aeb9ca;
}

</style>

</head>

<body>

<h1>KASHI BTC 15-MINUTE BOT</h1>

<div class="card">

<h2>Bot Status</h2>

<p class="green">Dashboard Online</p>

<p>Mode: Paper Trading</p>

<p class="yellow">Automatic Trading: OFF</p>

<p id="connection">Connecting to Kalshi...</p>

</div>


<div class="card">

<h2>Market Countdown</h2>

<p id="countdown" class="big">--:--</p>

<p id="marketPhase">Checking market...</p>

<p id="ticker">Market: --</p>

</div>


<div class="card">

<h2>BTC Market Prices</h2>

<div class="row">
<span>BTC Target</span>
<strong id="target">--</strong>
</div>

<div class="row">
<span>YES (UP) Ask</span>
<strong id="yesAsk">--</strong>
</div>

<div class="row">
<span>NO (DOWN) Ask</span>
<strong id="noAsk">--</strong>
</div>

<div class="row">
<span>YES Bid</span>
<strong id="yesBid">--</strong>
</div>

<div class="row">
<span>NO Bid</span>
<strong id="noBid">--</strong>
</div>

<small>
Prices exclude fees.
The market feed may be cached for 20 seconds.
</small>

</div>


<div class="card">

<h2>Entry Signal</h2>

<p id="signal" class="big yellow">WAIT</p>

<p id="signalReason">
Waiting for market information.
</p>

<small>
BUY UP / BUY DOWN signals require a validated
reference-price prediction model.
</small>

</div>


<div class="card">

<h2>Paper Position</h2>

<p>
Enter a trade you made or want to simulate.
This does not place an order on Kalshi.
</p>

<label for="side">Direction</label>

<select id="side">
<option value="YES">UP / YES</option>
<option value="NO">DOWN / NO</option>
</select>

<br><br>

<label for="entryPrice">Entry price per contract ($)</label>

<input
id="entryPrice"
type="number"
min="0.001"
max="1"
step="0.001"
placeholder="0.40">

<br><br>

<label for="quantity">Number of contracts</label>

<input
id="quantity"
type="number"
min="1"
step="1"
placeholder="5">

<br>

<button onclick="savePosition()">
Track Paper Position
</button>

<button
class="secondary"
onclick="clearPosition()">
Clear Position
</button>

<p id="positionStatus">
No paper position tracked.
</p>

</div>


<div class="card">

<h2>Profit & Exit Monitor</h2>

<div class="row">
<span>Current selling bid</span>
<strong id="exitBid">--</strong>
</div>

<div class="row">
<span>Gross P/L</span>
<strong id="profit">--</strong>
</div>

<div class="row">
<span>Gross return</span>
<strong id="profitPercent">--</strong>
</div>

<h2 id="exitSignal" class="yellow">
NO POSITION
</h2>

<p id="exitReason">
Enter a paper position to begin monitoring.
</p>

<small>
P/L excludes fees and assumes all contracts
could sell at the displayed bid.
Actual execution may differ.
</small>

</div>


<div class="card">

<h2>Risk Management</h2>

<p>Maximum Paper Trade: $5</p>

<p>Daily Loss Limit Target: $15</p>

<p>Early Profit Alert: +15%</p>

<p>Take Profit Target: +25%</p>

<p>Loss Warning: -15%</p>

<p>Exit Review: 90 seconds before close</p>

<p>Final Warning: 30 seconds before close</p>

<p class="yellow">
The daily loss limit is not yet enforced.
</p>

</div>


<div class="card">

<h2>Market Information</h2>

<p id="lastUpdate">Waiting for data...</p>

<p id="dataWarning"></p>

<small>
Paper position data is stored in this browser.
It is not synchronized across devices.
</small>

</div>


<script>

const MAX_TRADE = 5;

let market = null;

let position = null;

try {
    position = JSON.parse(
        localStorage.getItem("kashiPaperPosition")
    );
} catch (error) {
    position = null;
}

function money(value) {
    const number = Number(value);

    if (!Number.isFinite(number)) {
        return "--";
    }

    return "$" + number.toFixed(4);
}

function display(id, value) {
    document.getElementById(id).textContent = value;
}

function secondsRemaining() {

    if (!market || !market.close_time) {
        return null;
    }

    const close = Date.parse(market.close_time);

    if (!Number.isFinite(close)) {
        return null;
    }

    return Math.max(
        0,
        Math.floor((close - Date.now()) / 1000)
    );
}

function formatCountdown(seconds) {

    if (seconds === null) {
        return "--:--";
    }

    const minutes = Math.floor(seconds / 60);
    const remainder = seconds % 60;

    return String(minutes).padStart(2, "0")
        + ":"
        + String(remainder).padStart(2, "0");
}

function updateCountdown() {

    const seconds = secondsRemaining();

    display(
        "countdown",
        formatCountdown(seconds)
    );

    if (seconds === null) {
        display(
            "marketPhase",
            "Market information unavailable"
        );
        return;
    }

    if (seconds === 0) {
        display(
            "marketPhase",
            "MARKET CLOSED - WAIT FOR SETTLEMENT"
        );
    } else if (seconds <= 300) {
        display(
            "marketPhase",
            "EXIT MANAGEMENT ONLY - NO NEW ENTRIES"
        );
    } else {
        display(
            "marketPhase",
            "ENTRY WINDOW - FIRST 10 MINUTES"
        );
    }

    updateExitMonitor();
}

function savePosition() {

    if (!market || !market.market_active) {
        alert("No active market available.");
        return;
    }

    const seconds = secondsRemaining();

    if (seconds === null || seconds <= 300) {
        alert(
            "New paper entries are disabled "
            + "during the final five minutes."
        );
        return;
    }

    const side = document.getElementById(
        "side"
    ).value;

    const entry = Number(
        document.getElementById("entryPrice").value
    );

    const quantity = Number(
        document.getElementById("quantity").value
    );

    if (
        !Number.isFinite(entry)
        || entry <= 0
        || entry >= 1
        || !Number.isInteger(quantity)
        || quantity < 1
    ) {
        alert("Enter a valid price and quantity.");
        return;
    }

    const cost = entry * quantity;

    if (cost > MAX_TRADE) {
        alert(
            "Paper trade exceeds the $5 budget."
        );
        return;
    }

    position = {
        ticker: market.ticker,
        side: side,
        entry: entry,
        quantity: quantity,
        createdAt: new Date().toISOString()
    };

    localStorage.setItem(
        "kashiPaperPosition",
        JSON.stringify(position)
    );

    updateExitMonitor();
}

function clearPosition() {

    position = null;

    localStorage.removeItem(
        "kashiPaperPosition"
    );

    updateExitMonitor();
}

function updateExitMonitor() {

    if (!position) {

        display(
            "positionStatus",
            "No paper position tracked."
        );

        display("exitBid", "--");
        display("profit", "--");
        display("profitPercent", "--");
        display("exitSignal", "NO POSITION");

        display(
            "exitReason",
            "Enter a paper position to begin monitoring."
        );

        return;
    }

    display(
        "positionStatus",
        position.side
        + " | "
        + position.quantity
        + " contracts | Entry "
        + money(position.entry)
    );

    if (!market || !market.market_active) {

        display("exitSignal", "DATA UNAVAILABLE");

        display(
            "exitReason",
            "Cannot evaluate exit without active market data."
        );

        return;
    }

    if (position.ticker !== market.ticker) {

        display("exitBid", "--");
        display("profit", "--");
        display("profitPercent", "--");

        display(
            "exitSignal",
            "MARKET CHANGED"
        );

        display(
            "exitReason",
            "Your paper position belongs to a previous "
            + "market. Check its settlement result."
        );

        return;
    }

    const bid = Number(
        position.side === "YES"
            ? market.yes_bid
            : market.no_bid
    );

    if (
        !Number.isFinite(bid)
        || bid <= 0
        || bid > 1
    ) {

        display(
            "exitSignal",
            "NO VALID BID"
        );

        display(
            "exitReason",
            "Cannot calculate an executable exit estimate."
        );

        return;
    }

    const entryCost = (
        position.entry * position.quantity
    );

    const saleValue = (
        bid * position.quantity
    );

    const grossProfit = saleValue - entryCost;

    const profitPercent = (
        grossProfit / entryCost
    ) * 100;

    display("exitBid", money(bid));

    display(
        "profit",
        "$" + grossProfit.toFixed(2)
    );

    display(
        "profitPercent",
        profitPercent.toFixed(1) + "%"
    );

    const remaining = secondsRemaining();

    const fetched = Date.parse(
        market.fetched_at || ""
    );

    const dataAge = Date.now() - fetched;

    if (
        !Number.isFinite(dataAge)
        || dataAge > 30000
    ) {

        display(
            "exitSignal",
            "STALE PRICE - CHECK KALSHI"
        );

        display(
            "exitReason",
            "Price data is too old for a reliable exit alert."
        );

        return;
    }

    if (remaining === 0) {

        display(
            "exitSignal",
            "MARKET CLOSED"
        );

        display(
            "exitReason",
            "Wait for official settlement."
        );

    } else if (profitPercent >= 25) {

        display(
            "exitSignal",
            "TAKE PROFIT ALERT"
        );

        display(
            "exitReason",
            "Gross profit target reached. "
            + "Check fees and available liquidity."
        );

    } else if (profitPercent <= -15) {

        display(
            "exitSignal",
            "LOSS WARNING"
        );

        display(
            "exitReason",
            "Paper loss threshold reached. "
            + "Review the position."
        );

    } else if (remaining <= 30) {

        display(
            "exitSignal",
            "FINAL EXIT WARNING"
        );

        display(
            "exitReason",
            "Less than 30 seconds remain. "
            + "Check whether to sell or hold."
        );

    } else if (remaining <= 90) {

        display(
            "exitSignal",
            "EXIT REVIEW"
        );

        display(
            "exitReason",
            "Less than 90 seconds remain."
        );

    } else if (profitPercent >= 15) {

        display(
            "exitSignal",
            "EARLY PROFIT ALERT"
        );

        display(
            "exitReason",
            "Gross return exceeds 15%. "
            + "Consider protecting the gain."
        );

    } else {

        display(
            "exitSignal",
            "MONITOR POSITION"
        );

        display(
            "exitReason",
            "No configured exit threshold reached."
        );
    }
}

async function loadMarket() {

    try {

        const response = await fetch(
            "/api/kalshi",
            {cache: "no-store"}
        );

        if (!response.ok) {
            throw new Error(
                "Market endpoint returned "
                + response.status
            );
        }

        const data = await response.json();

        if (!data.connected) {

            display(
                "connection",
                data.status || "Market feed unavailable"
            );

            display(
                "dataWarning",
                "Market data unavailable. "
                + "Do not rely on previous prices."
            );

            market = null;
            updateCountdown();
            return;
        }

        if (!data.market_active) {

            display(
                "connection",
                "Connected - no active market"
            );

            market = null;
            updateCountdown();
            return;
        }

        market = data;

        display(
            "connection",
            "Kalshi Connected"
        );

        display(
            "ticker",
            "Market: " + data.ticker
        );

        display(
            "target",
            money(data.target_price)
        );

        display(
            "yesAsk",
            money(data.yes_ask)
        );

        display(
            "noAsk",
            money(data.no_ask)
        );

        display(
            "yesBid",
            money(data.yes_bid)
        );

        display(
            "noBid",
            money(data.no_bid)
        );

        display(
            "signal",
            "WAIT"
        );

        display(
            "signalReason",
            "A validated BTC reference-price model "
            + "is required before BUY signals."
        );

        display(
            "lastUpdate",
            "Data received: " + data.fetched_at
        );

        display(
            "dataWarning",
            "Prices are delayed by caching. "
            + "Verify prices in Kalshi before acting."
        );

        updateCountdown();

    } catch (error) {

        market = null;

        display(
            "connection",
            "Connection Error"
        );

        display(
            "dataWarning",
            error.message
        );

        updateCountdown();
    }
}

loadMarket();

setInterval(
    loadMarket,
    20000
);

setInterval(
    updateCountdown,
    1000
);

</script>

</body>
</html>
""")
@app.get("/api/brti")
def get_brti():

    api_key = os.getenv("KALSHI_API_KEY_ID")
    pem = os.getenv("KALSHI_PRIVATE_KEY")

    if not api_key or not pem:
        return {
            "connected": False,
            "status": "API credentials missing"
        }

    try:
        private_key = serialization.load_pem_private_key(
            pem.replace("\\n", "\n").encode(),
            password=None
        )

        timestamp = str(int(time.time() * 1000))

        path = "/trade-api/v2/cfbenchmarks/values"

        message = f"{timestamp}GET{path}".encode()

        if isinstance(private_key, Ed25519PrivateKey):
            signature = private_key.sign(message)
        else:
            signature = private_key.sign(
                message,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.DIGEST_LENGTH
                ),
                hashes.SHA256()
            )

        headers = {
            "KALSHI-ACCESS-KEY": api_key,
            "KALSHI-ACCESS-TIMESTAMP": timestamp,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(
                signature
            ).decode()
        }

        response = requests.get(
            "https://external-api-read.kalshi.com" + path,
            params={"id": "BRTI"},
            headers=headers,
            timeout=10
        )

        if response.status_code != 200:
            return {
                "connected": False,
                "status": "BRTI request unsuccessful",
                "http_status": response.status_code
            }

        return {
            "connected": True,
            "data": response.json().get("data"),
            "auto_trading": False
        }

    except Exception:
        return {
            "connected": False,
            "status": "BRTI connection or configuration error",
            "auto_trading": False
        }
# --------------------------------------------------
# BTC DIRECTIONAL BIAS
# --------------------------------------------------

BIAS_CACHE_SECONDS = 15
BIAS_NEUTRAL_PERCENT = 0.03
MOMENTUM_THRESHOLD_USD = 3.00

bias_cache_lock = threading.Lock()

bias_cache = {
    "data": None,
    "updated": 0
}


def calculate_directional_bias():

    now = time.monotonic()

    with bias_cache_lock:

        if (
            bias_cache["data"] is not None
            and now - bias_cache["updated"]
            < BIAS_CACHE_SECONDS
        ):
            return bias_cache["data"]

        result = {
            "connected": False,
            "bias": "WAIT",
            "recommendation": "WAIT",
            "reason": "Reference data unavailable",
            "auto_trading": False
        }

        # Existing Kalshi market-data function
        market = get_kalshi_data()

        if not market.get("connected"):
            result["reason"] = (
                "Kalshi market connection unavailable"
            )
            return result

        if not market.get("market_active"):
            result["reason"] = (
                "No active BTC 15-minute market"
            )
            return result

        # Existing authenticated BRTI function
        brti = get_brti()

        if not brti.get("connected"):
            result["reason"] = (
                "BRTI reference-price connection unavailable"
            )
            return result

        try:

            payload = brti["data"]["payload"]

            if not isinstance(payload, list):
                raise ValueError("Invalid BRTI payload")

            # Use valid timestamped observations.
            observations = []

            for item in payload:

                try:
                    price = float(item["value"])
                    timestamp = int(item["time"])

                    if price > 0:
                        observations.append(
                            (timestamp, price)
                        )

                except (KeyError, ValueError, TypeError):
                    continue

            observations.sort(key=lambda x: x[0])

            if len(observations) < 2:
                raise ValueError(
                    "Insufficient BRTI observations"
                )

            latest_timestamp, current_price = (
                observations[-1]
            )

            current_timestamp = int(
                time.time() * 1000
            )

            data_age_seconds = (
                current_timestamp - latest_timestamp
            ) / 1000

            if (
                data_age_seconds < -5
                or data_age_seconds > 30
            ):
                raise ValueError(
                    "BRTI data is stale or timestamp is invalid"
                )

            # Compare against a reading approximately
            # 20 seconds earlier.
            target_timestamp = (
                latest_timestamp - 20000
            )

            older = [
                item for item in observations
                if item[0] <= target_timestamp
            ]

            if not older:
                raise ValueError(
                    "Not enough BRTI history for momentum"
                )

            previous_price = older[-1][1]

            target = float(
                market["target_price"]
            )

            if target <= 0:
                raise ValueError(
                    "Invalid market target"
                )

            difference = current_price - target

            difference_percent = (
                difference / target
            ) * 100

            momentum = (
                current_price - previous_price
            )

            remaining = int(
                market["seconds_remaining"]
            )

            # --------------------------------------
            # DIRECTIONAL BIAS RULES
            # --------------------------------------

            if remaining <= 300:

                bias = "EXIT MANAGEMENT"

                reason = (
                    "Final five minutes. "
                    "New entries are disabled."
                )

            elif (
                abs(difference_percent)
                < BIAS_NEUTRAL_PERCENT
            ):

                bias = "NEUTRAL"

                reason = (
                    "Bitcoin is too close to "
                    "the settlement target."
                )

            elif (
                difference_percent
                >= BIAS_NEUTRAL_PERCENT
                and momentum
                >= MOMENTUM_THRESHOLD_USD
            ):

                bias = "UP"

                reason = (
                    "BRTI is above the target "
                    "and short-term momentum is positive."
                )

            elif (
                difference_percent
                <= -BIAS_NEUTRAL_PERCENT
                and momentum
                <= -MOMENTUM_THRESHOLD_USD
            ):

                bias = "DOWN"

                reason = (
                    "BRTI is below the target "
                    "and short-term momentum is negative."
                )

            else:

                bias = "NEUTRAL"

                reason = (
                    "Price position and momentum "
                    "do not provide a clear directional bias."
                )

            result = {
                "connected": True,
                "ticker": market.get("ticker"),
                "brti_price": round(
                    current_price, 2
                ),
                "target_price": round(
                    target, 2
                ),
                "difference_usd": round(
                    difference, 2
                ),
                "difference_percent": round(
                    difference_percent, 4
                ),
                "momentum_20s_usd": round(
                    momentum, 2
                ),
                "seconds_remaining": remaining,
                "data_age_seconds": round(
                    data_age_seconds, 1
                ),
                "bias": bias,
                "recommendation": "WAIT",
                "reason": reason,
                "auto_trading": False
            }

            bias_cache["data"] = result

            bias_cache["updated"] = (
                time.monotonic()
            )

            return result

        except (
            KeyError,
            TypeError,
            ValueError,
            IndexError
        ) as error:

            result["reason"] = str(error)

            return result


@app.get("/api/bias")
def directional_bias_endpoint():

    return calculate_directional_bias()
