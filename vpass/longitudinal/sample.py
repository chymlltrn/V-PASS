"""Synthetic daily panels with exposure determined after the time-varying marker."""

import numpy as np
import pandas as pd
from scipy.special import expit
from .engine import TRIAL, SERIES


def sample(design, seed=9342):
    rng = np.random.default_rng(seed)
    n, m = (1300, 42) if design == TRIAL else (480, 390)
    t = np.arange(m)[None, :]
    birthday = rng.integers(13000, 26700, n) if design == TRIAL else rng.integers(35, 105, n)
    age = birthday[:, None] + t
    if design == TRIAL:
        l = rng.normal(size=(n, m))
        for k in range(1, m):
            l[:, k] += 0.56 * l[:, k - 1]
        l = l.round(5)
        init = rng.random((n, m)) < expit(-3.4 + 0.4 * l + 0.015 * (age / 365 - 50) - 0.007 * t)
        a = init & (init.cumsum(1) == 1)
        y = rng.random((n, m)) < expit(-4.15 + 0.25 * l - 0.4 * a.cumsum(1) + 0.02 * (age / 365 - 50))
        y &= y.cumsum(1) == 1
    elif design == SERIES:
        delta = t - rng.integers(26, m - 29, n)[:, None]
        a = delta == 0
        y = rng.random((n, m)) < 0.008 * np.exp(
            0.26 * np.cos(t / 58)
            - 0.04 * (age // 90)
            + 1.3 * (delta == 0)
            + 0.6 * ((delta >= 1) & (delta <= 7))
        )
    else:
        raise ValueError("未支持的设计")
    start = np.datetime64("2023-01-01")
    frame = pd.DataFrame(
        dict(
            pid=np.repeat(np.arange(n), m),
            date=np.tile(start + t[0], n),
            birth_date=np.repeat(start - birthday, m),
            vaccinated=a.astype(int).ravel(),
            event=y.astype(int).ravel(),
        )
    )
    if design == TRIAL:
        frame["risk"] = l.ravel()
    return frame.to_csv(index=False, lineterminator="\n").encode()
