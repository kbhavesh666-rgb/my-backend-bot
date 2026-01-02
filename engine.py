import ccxt
import pandas as pd
import numpy as np
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

# Sirf Binance (Tez aur Accurate)
exchange = ccxt.binance() 

# --- SIGNAL MEMORY (LOCKING KE LIYE) ---
# Format: "BTC/USDT": {"signal": "BUY", "entry": 65000, "sl": 64000, "tp": 67000}
signal_memory = {}

class BinanceProEngine:
    def __init__(self, symbol, timeframe):
        self.symbol = symbol.replace(" ", "").upper()
        # Auto-format common symbols
        if "/" not in self.symbol and "USDT" in self.symbol:
            self.symbol = self.symbol.replace("USDT", "/USDT")
        
        self.timeframe = timeframe

    # --- 1. SMC: ORDER BLOCKS (OB) ---
    def check_order_block(self, df):
        try:
            last = df.iloc[-1]
            prev = df.iloc[-2] # Current Move
            ob_candle = df.iloc[-3] # Potential OB
            
            # Simple Logic for Detection
            if prev['close'] > prev['open'] and ob_candle['close'] < ob_candle['open']: # Red then Green
                if prev['close'] > ob_candle['high']: # Engulfed
                    return "🛡️ Bullish Order Block (Support)"
            
            if prev['close'] < prev['open'] and ob_candle['close'] > ob_candle['open']: # Green then Red
                if prev['close'] < ob_candle['low']: # Engulfed
                    return "🚧 Bearish Order Block (Resistance)"
        except: pass
        return None

    # --- 2. SMC: FAIR VALUE GAPS (FVG) ---
    def check_fvg(self, df):
        try:
            c1 = df.iloc[-3]
            c3 = df.iloc[-1]
            # Bullish FVG (Gap Up)
            if c3['low'] > c1['high']: return "🔥 Bullish FVG (Magnet Area)"
            # Bearish FVG (Gap Down)
            if c3['high'] < c1['low']: return "🧲 Bearish FVG (Magnet Area)"
        except: pass
        return None

    # --- 3. RISK MANAGEMENT (ATR) ---
    def calculate_atr(self, df, period=14):
        high_low = df['high'] - df['low']
        high_close = np.abs(df['high'] - df['close'].shift())
        low_close = np.abs(df['low'] - df['close'].shift())
        ranges = pd.concat([high_low, high_close, low_close], axis=1)
        true_range = np.max(ranges, axis=1)
        return true_range.rolling(period).mean().iloc[-1]

    def analyze(self):
        res = {"Symbol": self.symbol, "Price": 0, "Signal": "WAIT", "Confidence": 0, "Entry": 0, "StopLoss": 0, "TakeProfit": 0, "Mentor": [], "ChartData": []}
        
        try:
            ohlcv = exchange.fetch_ohlcv(self.symbol, timeframe=self.timeframe, limit=100)
            if not ohlcv: return res
            df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])

            # Indicators
            df['EMA200'] = df['close'].ewm(span=200).mean()
            delta = df['close'].diff()
            gain = delta.where(delta > 0, 0).rolling(14).mean()
            loss = -delta.where(delta < 0, 0).rolling(14).mean()
            df['RSI'] = 100 - (100 / (1 + (gain/loss)))

            curr_p = df['close'].iloc[-1]
            ema = df['EMA200'].iloc[-1]
            rsi = df['RSI'].iloc[-1]
            atr = self.calculate_atr(df)

            # --- LOGIC ENGINE ---
            trend = "UPTREND" if curr_p > ema else "DOWNTREND"
            smc_ob = self.check_order_block(df)
            smc_fvg = self.check_fvg(df)
            
            # Mentor Explanation Builder
            logic_explained = [f"Trend is {trend} (EMA 200)", f"RSI Momentum: {round(rsi, 1)}"]
            if smc_ob: logic_explained.append(smc_ob)
            if smc_fvg: logic_explained.append(smc_fvg)

            # --- RAW SIGNAL GENERATION ---
            new_signal = "WAIT"
            confidence = 0

            # BUY SCENARIO
            if trend == "UPTREND":
                if rsi < 70: 
                    score = 50
                    if rsi < 45: score += 20 
                    if smc_ob == "🛡️ Bullish Order Block (Support)": score += 20
                    if smc_fvg == "🔥 Bullish FVG (Magnet Area)": score += 10
                    
                    if score >= 60: new_signal = "BUY"
                    confidence = score

            # SELL SCENARIO
            elif trend == "DOWNTREND":
                if rsi > 30: 
                    score = 50
                    if rsi > 55: score += 20 
                    if smc_ob == "🚧 Bearish Order Block (Resistance)": score += 20
                    if smc_fvg == "🧲 Bearish FVG (Magnet Area)": score += 10
                    
                    if score >= 60: new_signal = "SELL"
                    confidence = score

            # --- SIGNAL LOCKING MECHANISM (Jadui Hissa) ---
            global signal_memory
            last_state = signal_memory.get(self.symbol, {})

            final_signal = new_signal
            final_entry = curr_p
            final_sl = 0
            final_tp = 0
            is_locked = False

            # Case 1: HOLDING LOGIC
            # Agar purana signal BUY tha, aur Trend abhi bhi UPTREND hai (Bhaly RSI thora hil jaye)
            # To hum Purani Entry/SL/TP ko LOCK rakhenge.
            if last_state.get("signal") == "BUY" and trend == "UPTREND":
                final_signal = "BUY"
                final_entry = last_state["entry"] # Lock Entry
                final_sl = last_state["sl"]       # Lock SL
                final_tp = last_state["tp"]       # Lock TP
                confidence = 90                   # Confidence High on Hold
                is_locked = True
                logic_explained.append("🔒 Trade Locked (Trend Continuing)")

            elif last_state.get("signal") == "SELL" and trend == "DOWNTREND":
                final_signal = "SELL"
                final_entry = last_state["entry"]
                final_sl = last_state["sl"]
                final_tp = last_state["tp"]
                confidence = 90
                is_locked = True
                logic_explained.append("🔒 Trade Locked (Trend Continuing)")

            # Case 2: NEW TRADE (FRESH CALCULATION)
            else:
                # Agar Signal naya hai, to abhi k hisab se SL/TP banao
                if new_signal == "BUY":
                    final_sl = curr_p - (atr * 1.5)
                    final_tp = curr_p + (atr * 2.5)
                    final_entry = curr_p
                elif new_signal == "SELL":
                    final_sl = curr_p + (atr * 1.5)
                    final_tp = curr_p - (atr * 2.5)
                    final_entry = curr_p
            
            # --- MEMORY UPDATE ---
            if final_signal != "WAIT":
                signal_memory[self.symbol] = {
                    "signal": final_signal,
                    "entry": final_entry,
                    "sl": final_sl,
                    "tp": final_tp
                }
            else:
                # Agar WAIT ho gaya to memory saaf krdo
                if self.symbol in signal_memory: del signal_memory[self.symbol]

            # Chart Data
            chart_data = [{"time": int(r['timestamp']/1000)+18000, "open":r['open'], "high":r['high'], "low":r['low'], "close":r['close']} for _,r in df.tail(100).iterrows()]

            return {
                "Symbol": self.symbol, "Price": round(curr_p, 4), "Signal": final_signal, 
                "Confidence": f"{confidence}%", "Entry": round(final_entry, 4), 
                "StopLoss": round(final_sl, 4), "TakeProfit": round(final_tp, 4), 
                "Mentor": logic_explained, "ChartData": chart_data
            }

        except Exception as e:
            print("Error:", e)
            return res

@app.get("/analyze")
def run(symbol: str = "BTC/USDT", interval: str = "1h"):
    bot = BinanceProEngine(symbol, interval)
    return bot.analyze()

if __name__ == "__main__": uvicorn.run(app, host="127.0.0.1", port=8000)