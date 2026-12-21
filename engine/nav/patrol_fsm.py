# -*- coding: utf-8 -*-
"""V4/05 平台巡逻高层阶段（P2：映射在 Navigator 的 action state 之上）"""
from enum import Enum


class PatrolPhase(str, Enum):
    OBSERVE = "OBSERVE"
    PLAN = "PLAN"
    EXECUTE = "EXECUTE"
    VERIFY = "VERIFY"
    RECOVER = "RECOVER"
    ARRIVED = "ARRIVED"
    POSITIONING = "POSITIONING"
    DWELLING = "DWELLING"
