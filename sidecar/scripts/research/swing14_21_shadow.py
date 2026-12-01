"""Read-only TWS shadow books; NO order API. Synthetic fills are not paper fills."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
from datetime import date, datetime, timezone
import json
from math import isfinite
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from swing14_21_candidates import Quote, Structure, build_candidates

ET = ZoneInfo('America/New_York')
UTC = timezone.utc
MAX_AGE = 60
FEE = 2.0  # hypothetical round trip USD per leg, not an IBKR fee schedule


def paper_account(accounts, expected):
    """Fail closed even if the socket is on the usual paper port."""
    return bool(re.fullmatch(r'DUM?\d+', expected) and list(accounts) == [expected])


def valid_mark(q, now):
    return (q.standard_contract and q.as_of.tzinfo is not None
            and 0 <= (now - q.as_of).total_seconds() <= MAX_AGE
            and all(isfinite(x) for x in (q.bid, q.ask))
            and 0 < q.bid <= q.ask
            and (q.ask - q.bid) / ((q.bid + q.ask) / 2) <= .20)


def advance(state, quotes, spot, now, *, allow_entry=True):
    """Independent counterfactual books, one combo each; never pooled capital.

    Enter once per structure/day on first eligible observation. Exit at first
    observed executable mark for TP/stop/clock; no assumed barrier fills.
    Expired/unpriceable positions remain unresolved, never valued at zero.
    """
    day = now.astimezone(ET).date()
    by_id = {}
    duplicates = set()
    for q in quotes:
        if q.con_id in by_id:
            duplicates.add(q.con_id)
        by_id[q.con_id] = q
    for i in duplicates:
        by_id.pop(i, None)
    candidates = build_candidates(quotes, now=now, session_date=day, spot=spot,
                                  fee_per_leg_round_trip=FEE) if allow_entry and isfinite(spot) and spot > 0 else {}
    events = []
    for kind in Structure:
        book = state.setdefault('books', {}).setdefault(kind.value, {'last_entry': None, 'position': None, 'realized': 0.0})
        p = book['position']
        if p:
            expiry = date.fromisoformat(p['expiry'])
            marks = [by_id.get(l['con_id']) for l in p['legs']]
            if day >= expiry or not all(q and valid_mark(q, now) and q.symbol == 'SPY'
                    and q.expiry == expiry and q.right == l['right'] and q.strike == l['strike']
                    for q, l in zip(marks, p['legs'])):
                events.append({'kind': kind.value, 'event': 'UNPRICED', 'time': now.isoformat()})
                continue
            close = sum(q.bid if l['side'] == 1 else -q.ask for q, l in zip(marks, p['legs']))
            pnl = 100 * (close - p['debit']) - p['fee']
            held = (day - date.fromisoformat(p['opened'])).days
            reason = ('STOP' if pnl <= -.5 * p['risk'] else
                      'TP' if pnl >= .5 * abs(p['debit']) * 100 else
                      'CLOCK' if held >= 5 or (expiry-day).days <= 5 else None)
            events.append({'kind': kind.value, 'event': reason or 'MARK', 'pnl': round(pnl, 2), 'time': now.isoformat()})
            if reason:
                book['realized'] += pnl
                book['position'] = None
            continue
        c = candidates.get(kind)
        if c is None or book['last_entry'] == day.isoformat():
            continue
        p = {'opened': day.isoformat(), 'expiry': c.legs[0].quote.expiry.isoformat(),
             'debit': c.entry_debit, 'fee': c.fee_reserve, 'risk': c.max_expiry_loss,
             'legs': [{'con_id': l.quote.con_id, 'right': l.quote.right, 'strike': l.quote.strike,
                       'side': l.side} for l in c.legs]}
        book['position'] = p
        book['last_entry'] = day.isoformat()
        events.append({'kind': kind.value, 'event': 'OPEN', 'position': p, 'time': now.isoformat()})
    state.setdefault('events', []).extend(events)
    return events


def save_state(path, state):
    tmp = path.with_suffix(path.suffix + '.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(state, f, allow_nan=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def timestamp(t):
    v = getattr(t, 'time', None)
    return v if isinstance(v, datetime) and v.tzinfo is not None else None


def live_nbbo(t, now):
    stamp = timestamp(t)
    return (getattr(t, 'marketDataType', None) == 1 and stamp is not None
            and 0 <= (now-stamp).total_seconds() <= MAX_AGE
            and all(isfinite(x) for x in (t.bid, t.ask)) and 0 < t.bid <= t.ask)


async def scan(ib, state):
    """One bounded snapshot, using actual qualified option conIds.

    Ticker timestamps are receipt times, not independent exchange timestamps
    for both sides of the NBBO. This observer is not a production fill model.
    """
    from ib_async import Stock, Option, Contract
    stock = Stock('SPY', 'SMART', 'USD')
    result = await asyncio.wait_for(ib.qualifyContractsAsync(stock), 20)
    if len(result) != 1 or not stock.conId:
        raise RuntimeError('SPY qualification failed')
    tickers = await asyncio.wait_for(ib.reqTickersAsync(stock), 25)
    now = datetime.now(UTC)
    if len(tickers) != 1 or not live_nbbo(tickers[0], now):
        raise RuntimeError('fresh live SPY bid/ask unavailable')
    spot = (tickers[0].bid + tickers[0].ask) / 2
    day = now.astimezone(ET).date()
    chains = await asyncio.wait_for(ib.reqSecDefOptParamsAsync('SPY', '', 'STK', stock.conId), 20)
    chain = next((c for c in chains if c.exchange == 'SMART' and c.tradingClass == 'SPY' and c.multiplier == '100'), None)
    options = []
    if chain:
        expiries = [e for e in chain.expirations if 14 <= (datetime.strptime(e, '%Y%m%d').date()-day).days <= 21]
        if expiries:
            exp = min(expiries, key=lambda e: (abs((datetime.strptime(e, '%Y%m%d').date()-day).days-18), e))
            strikes = sorted((float(k) for k in chain.strikes if .92*spot <= k <= 1.08*spot), key=lambda k: (abs(k-spot), k))[:32]
            options = [Option('SPY', exp, k, r, 'SMART', multiplier='100', currency='USD', tradingClass='SPY') for k in strikes for r in ('C', 'P')]
    # Reprice existing positions even when they are below the entry tenor.
    for b in state.get('books', {}).values():
        p = b['position']
        if p:
            options.extend(Contract(conId=l['con_id'], exchange='SMART', secType='OPT') for l in p['legs'])
    if not options:
        return [], spot, datetime.now(UTC)
    qualified = await asyncio.wait_for(ib.qualifyContractsAsync(*options), 45)
    unique = {c.conId: c for c in qualified if c.conId and c.symbol == 'SPY' and c.secType == 'OPT'
              and c.tradingClass == 'SPY' and c.multiplier == '100' and c.currency == 'USD'}
    if not unique:
        return [], spot, datetime.now(UTC)
    ticks = await asyncio.wait_for(ib.reqTickersAsync(stock, *unique.values()), 45)
    now = datetime.now(UTC)
    quotes = []
    spot = float('nan')
    for t in ticks:
        if t.contract.conId == stock.conId:
            if live_nbbo(t, now):
                spot = (t.bid + t.ask) / 2
            continue
        if not live_nbbo(t, now):
            continue
        c = t.contract
        g = getattr(t, 'modelGreeks', None)
        delta = getattr(g, 'delta', float('nan')) if g else float('nan')
        if delta is None:
            delta = float('nan')
        quotes.append(Quote('SPY', datetime.strptime(c.lastTradeDateOrContractMonth, '%Y%m%d').date(),
                            c.right, c.strike, t.bid, t.ask, delta, timestamp(t), True, c.conId))
    return quotes, spot, now


async def main(args):
    from ib_async import IB
    path = Path(args.state)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(path.suffix + '.lock')
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.close(fd)
    ib = IB()
    try:
        state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'schema': 1, 'books': {}, 'events': []}
        if state.get('schema') != 1:
            raise RuntimeError('unexpected shadow ledger version')
        await ib.connectAsync('127.0.0.1', 7497, clientId=args.client_id, readonly=True, timeout=15)
        if not paper_account(ib.managedAccounts(), args.paper_account):
            raise RuntimeError('expected exactly the explicitly allowed DU paper account')
        ib.reqMarketDataType(1)
        while True:
            if not ib.isConnected() or not paper_account(ib.managedAccounts(), args.paper_account):
                raise RuntimeError('paper connection lost; restart explicitly')
            now = datetime.now(ET)
            if now.weekday() < 5 and (10, 0) <= (now.hour, now.minute) <= (15, 30):
                try:
                    quotes, spot, utc = await scan(ib, state)
                    local = utc.astimezone(ET)
                    if local.weekday() < 5 and (10, 0) <= (local.hour, local.minute) <= (15, 30):
                        events = advance(state, quotes, spot, utc)
                        save_state(path, state)
                        print(json.dumps({'quotes': len(quotes), 'events': events}, allow_nan=False), flush=True)
                except (RuntimeError, TimeoutError) as exc:
                    print(f'SHADOW SKIP: {exc}', flush=True)
            else:
                print('SHADOW SKIP: outside observer window (ET)', flush=True)
            if not args.watch:
                break
            await asyncio.sleep(args.interval)
    finally:
        ib.disconnect()
        lock.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--paper-account', required=True)
    parser.add_argument('--client-id', type=int, required=True)
    parser.add_argument('--state', required=True)
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--interval', type=int, default=300)
    args = parser.parse_args()
    if args.client_id <= 0 or args.interval < 120:
        parser.error('positive unused client ID and interval >= 120 seconds required')
    asyncio.run(main(args))
