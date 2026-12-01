"""Offline 14-21 DTE option candidate construction; NO broker or order API.

Consumes an explicitly timestamped, standard-contract SPY NBBO snapshot.
This is a research utility, not a signal, a validated strategy, or a runner.
All prices are USD/share, risk and fees are USD per one 100-share combo.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from math import isfinite, inf
from typing import Iterable


class Structure(str, Enum):
    PUT_CREDIT = 'put_credit'
    CALL_CREDIT = 'call_credit'
    CALL_DEBIT = 'call_debit'
    PUT_DEBIT = 'put_debit'
    IRON_CONDOR = 'iron_condor'
    LONG_STRADDLE = 'long_straddle'
    LONG_STRANGLE = 'long_strangle'


@dataclass(frozen=True)
class Quote:
    symbol: str
    expiry: date
    right: str
    strike: float
    bid: float
    ask: float
    delta: float
    as_of: datetime
    standard_contract: bool
    con_id: int


@dataclass(frozen=True)
class Leg:
    quote: Quote
    side: int  # +1 long, -1 short


@dataclass(frozen=True)
class Candidate:
    structure: Structure
    legs: tuple[Leg, ...]
    entry_debit: float  # negative means credit
    exit_credit: float  # current executable liquidation, before fees
    max_expiry_loss: float  # not a bound on interim assignment/margin exposure
    max_expiry_profit: float
    fee_reserve: float

    @property
    def immediate_round_trip_pnl(self) -> float:
        return 100 * (self.exit_credit - self.entry_debit) - self.fee_reserve


def _valid(q: Quote, now: datetime, as_of_date: date, max_age: timedelta) -> bool:
    if q.as_of.tzinfo is None or q.as_of.utcoffset() is None:
        return False
    age = now - q.as_of
    return (
        q.symbol == 'SPY' and q.standard_contract and q.con_id > 0
        and q.right in ('C', 'P') and 14 <= (q.expiry - as_of_date).days <= 21
        and all(isfinite(x) for x in (q.strike, q.bid, q.ask, q.delta))
        and q.strike > 0 and 0 < q.bid <= q.ask
        and (q.ask - q.bid) / ((q.ask + q.bid) / 2) <= .20
        and (0 < q.delta <= 1 if q.right == 'C' else -1 <= q.delta < 0)
        and timedelta(0) <= age <= max_age
    )


def _price(structure: Structure, legs: tuple[Leg, ...], fee_per_leg_round_trip: float) -> Candidate | None:
    if len({x.quote.con_id for x in legs}) != len(legs):
        return None
    debit = sum(x.quote.ask if x.side == 1 else -x.quote.bid for x in legs)
    close = sum(x.quote.bid if x.side == 1 else -x.quote.ask for x in legs)
    credit_structures = {Structure.PUT_CREDIT, Structure.CALL_CREDIT, Structure.IRON_CONDOR}
    if (structure in credit_structures and debit >= 0) or (structure not in credit_structures and debit <= 0):
        return None
    fee = fee_per_leg_round_trip * len(legs)
    # Piecewise-linear expiration P&L: extrema at zero, strikes, or the upper tail.
    def pnl(spot: float) -> float:
        intrinsic = sum(x.side * max(0.0, (spot - x.quote.strike) if x.quote.right == 'C'
                                       else (x.quote.strike - spot)) for x in legs)
        return 100 * (intrinsic - debit) - fee
    values = [pnl(s) for s in {0.0, *(x.quote.strike for x in legs)}]
    upper_slope = sum(x.side for x in legs if x.quote.right == 'C')
    if upper_slope < 0:
        return None
    loss = max(0.0, -min(values))
    profit = inf if upper_slope > 0 else max(values)
    if not isfinite(loss) or loss <= 0 or profit <= 0:
        return None
    return Candidate(structure, legs, debit, close, loss, profit, fee)


def build_candidates(quotes: Iterable[Quote], *, now: datetime, session_date: date,
                     spot: float, fee_per_leg_round_trip: float,
                     width: float = 5.0, max_age_seconds: float = 60.0,
                     max_loss_per_combo: float = 500.0) -> dict[Structure, Candidate]:
    """Construct fixed hypotheses, with no signals or order submission.

    session_date is the caller's verified exchange session date (ET).
    Target 18 calendar DTE, 0.20 absolute delta short, 0.50 long debit,
    0.25 long strangle. Exact $5 wings by default, otherwise skip.
    All legs must be same expiry; stale/missing/crossed/wide quotes are rejected.
    The caller must separately establish synchronized, live, non-delayed NBBO,
    deliverables, corporate actions, session calendar, and portfolio exposures.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('now must be timezone-aware')
    if not all(isfinite(x) and x > 0 for x in (spot, width, max_age_seconds, max_loss_per_combo)):
        raise ValueError('invalid positive input')
    if not isfinite(fee_per_leg_round_trip) or fee_per_leg_round_trip < 0:
        raise ValueError('invalid fee')
    clean = [q for q in quotes if _valid(q, now, session_date, timedelta(seconds=max_age_seconds))]
    if not clean:
        return {}
    expiry = min({q.expiry for q in clean}, key=lambda e: (abs((e-session_date).days-18), e))
    clean = [q for q in clean if q.expiry == expiry]
    keys = [(q.right, q.strike) for q in clean]
    if len(keys) != len(set(keys)) or len({q.con_id for q in clean}) != len(clean):
        return {}
    by_key = {(q.right, q.strike): q for q in clean}

    def pick(right: str, delta: float, otm: bool = False) -> Quote | None:
        pool = [q for q in clean if q.right == right and abs(abs(q.delta)-delta) <= .10 and
                (not otm or (q.strike < spot if right == 'P' else q.strike > spot))]
        return min(pool, key=lambda q: (abs(abs(q.delta)-delta), abs(q.strike-spot), q.strike), default=None)

    def vertical(right: str, short: bool) -> tuple[Leg, ...]:
        anchor = pick(right, .20 if short else .50, otm=short)
        if anchor is None:
            return ()
        offset = width if right == 'C' else -width
        wing = by_key.get((right, anchor.strike + offset))
        if wing is None:
            return ()
        side = -1 if short else 1
        return Leg(anchor, side), Leg(wing, -side)

    def two_long(call: Quote | None, put: Quote | None) -> tuple[Leg, ...]:
        return (Leg(call, 1), Leg(put, 1)) if call and put else ()

    pc, cc = vertical('P', True), vertical('C', True)
    atm = min({q.strike for q in clean if q.right == 'C' and ('P', q.strike) in by_key},
              key=lambda k: (abs(k-spot), k), default=None)
    straddle = two_long(by_key.get(('C', atm)), by_key.get(('P', atm))) if atm is not None else ()
    condor = pc + cc if pc and cc and pc[0].quote.strike < cc[0].quote.strike else ()
    structures = {
        Structure.PUT_CREDIT: pc, Structure.CALL_CREDIT: cc,
        Structure.CALL_DEBIT: vertical('C', False), Structure.PUT_DEBIT: vertical('P', False),
        Structure.IRON_CONDOR: condor, Structure.LONG_STRADDLE: straddle,
        Structure.LONG_STRANGLE: two_long(pick('C', .25, True), pick('P', .25, True)),
    }
    out = {}
    for kind, legs in structures.items():
        if not legs:
            continue
        candidate = _price(kind, legs, fee_per_leg_round_trip)
        if candidate and candidate.max_expiry_loss <= max_loss_per_combo:
            out[kind] = candidate
    return out
