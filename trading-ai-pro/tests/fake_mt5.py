"""Doble de prueba del módulo MetaTrader5. DATOS SINTÉTICOS — solo para tests, no son datos de mercado."""
from types import SimpleNamespace

import numpy as np

RATE_DTYPE = [("time", "<i8"), ("open", "<f8"), ("high", "<f8"), ("low", "<f8"), ("close", "<f8"),
              ("tick_volume", "<u8"), ("spread", "<i4"), ("real_volume", "<u8")]


class FakeMT5:
    TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_M15, TIMEFRAME_M30 = 1, 5, 15, 30
    TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1 = 16385, 16388, 16408
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1

    def __init__(self, now_server_s: int, bid=100.0, ask=100.5, init_ok=True):
        self.now_server_s = now_server_s
        self.bid, self.ask = bid, ask
        self.tick_time_msc = now_server_s * 1000
        self.init_ok = init_ok
        self.connected = True
        self.rates = None

    def initialize(self, *a, **k):
        return self.init_ok

    def shutdown(self):
        return True

    def last_error(self):
        return (-10004, "No IPC connection") if not self.init_ok else (1, "Success")

    def symbol_select(self, s, enable):
        return True

    def terminal_info(self):
        return SimpleNamespace(connected=self.connected, trade_allowed=False, ping_last=35000,
                               company="FAKE", build=1)

    def account_info(self):
        return SimpleNamespace(login=12345678, server="FAKE-Demo", currency="USD", leverage=100,
                               balance=1000.0, equity=1000.0, margin_free=1000.0, trade_mode=0)

    def symbol_info(self, s):
        return SimpleNamespace(description="Fake", digits=2, point=0.01, trade_contract_size=1.0,
                               volume_min=0.01, volume_max=100.0, volume_step=0.01, trade_tick_size=0.01,
                               trade_tick_value=0.01, currency_base="BTC", currency_profit="USD",
                               currency_margin="BTC", spread_float=True, trade_mode=4, visible=True,
                               spread=round((self.ask - self.bid) / 0.01))

    def symbol_info_tick(self, s):
        return SimpleNamespace(time=self.tick_time_msc // 1000, bid=self.bid, ask=self.ask, last=0.0,
                               volume=0, time_msc=self.tick_time_msc, flags=6, volume_real=0.0)

    def copy_rates_from_pos(self, s, tf, start, count):
        return self.rates

    def order_calc_margin(self, kind, s, vol, price):
        return vol * price / 100


def make_rates(start_server_s: int, step: int, n: int, base=100.0):
    rows = []
    for i in range(n):
        o = base + i
        rows.append((start_server_s + i * step, o, o + 2, o - 1, o + 1, 10, 50, 0))
    return np.array(rows, dtype=RATE_DTYPE)
