from . import (  # noqa: F401
    bit,
    buaa,
    fudan,
    hitsz,
    hust,
    nankai,
    nju,
    nudt,
    nwpu,
    pku,
    pkusz,
    seu,
    shtech,
    sjtu,
    sysu,
    thsz,
    tju,
    tsinghua,
    uestc,
    ustc,
    xidian,
    xjtu,
    zju,
)
from .base import REGISTRY, SchoolAdapter  # noqa: F401


def get_adapter(school_code: str) -> SchoolAdapter:
    if school_code not in REGISTRY:
        raise KeyError(
            f"No adapter for school '{school_code}'. Registered: {sorted(REGISTRY)}"
        )
    return REGISTRY[school_code]()
