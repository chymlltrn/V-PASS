"""第一轨强约束规则库加载与 Pydantic v2 参数锁校验器。"""
from pathlib import Path
from typing import Literal, List, Tuple, Optional
import yaml
from pydantic import BaseModel, Field, model_validator


class HardRuleRegistry:
    def __init__(self, yaml_path: Optional[Path] = None):
        if yaml_path is None:
            yaml_path = Path(__file__).parent / "track1_rules.yaml"
        with open(yaml_path, "r", encoding="utf-8") as f:
            self.raw = yaml.safe_load(f)
        self.studies = self.raw["studies"]
        self.phecode_tree = self.raw["phecode_tree"]
        self.negative_controls = self.raw["negative_controls"]
        self.policy = self.raw["enclave_policy"]


class TTESevenElements(BaseModel):
    eligibility_criteria: str
    treatment_strategies: str
    assignment_procedures: str
    followup_period: str
    outcome_definition: str
    causal_contrast: str
    statistical_analysis: str


class LockedStudyProtocol(BaseModel):
    protocol_id: str
    study_key: str
    title: str
    route: Literal["ROUTE_A_TTE", "ROUTE_B_SAFETY"]
    vaccine_rule_id: str
    primary_phenotype_rule_id: str
    washout_days: int = Field(ge=30, le=730)
    followup_or_obs_days: int = Field(ge=28, le=3650)
    grace_period_days: int = Field(default=0, ge=0, le=90)
    primary_risk_window: Optional[Tuple[int, int]] = None
    control_window: Optional[Tuple[int, int]] = None
    estimators: List[str]
    covariates: List[str]
    negative_control_rule_id: str = "RULE-NC-POOL-301"
    tte_seven_elements: Optional[TTESevenElements] = None
    supporting_pmids: List[str] = Field(default_factory=list)
    loaded_skills: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def enforce_track1_lock(self):
        reg = HardRuleRegistry()
        if self.study_key not in reg.studies:
            raise ValueError(f"非法研究模板标识: {self.study_key}")
        st = reg.studies[self.study_key]
        if self.vaccine_rule_id != st["vaccine_rule_id"]:
            raise ValueError(f"疫苗规则ID篡改拦截: {self.vaccine_rule_id} != {st['vaccine_rule_id']}")
        if self.primary_phenotype_rule_id != st["primary_phenotype_rule_id"]:
            raise ValueError(f"结局规则ID篡改拦截: {self.primary_phenotype_rule_id} != {st['primary_phenotype_rule_id']}")
        if self.washout_days != st["washout_days"]:
            raise ValueError(f"洗脱期篡改拦截: 传入 {self.washout_days} 天 != 临床审核锁定值 {st['washout_days']} 天")
        return self
