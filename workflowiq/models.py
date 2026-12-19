from typing import Literal
from pydantic import BaseModel, Field, ConfigDict, FiniteFloat
Department=Literal["HR","Finance","Legal","Marketing","IT","Operations"]
Skill=Literal["hr","finance","legal","marketing","it","retrieve","extract","redact","evaluate","admin_record","mcp_lookup"]
class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
class Step(Strict):
    agent_id: str=Field(min_length=1,max_length=64,pattern=r"^[a-zA-Z0-9_-]+$")
    approval: bool=False
class Workflow(Strict):
    name:str=Field(min_length=1,max_length=120)
    department:Department
    steps:list[Step]=Field(min_length=1,max_length=12)
    baseline_minutes:float=Field(ge=0,le=1440,allow_inf_nan=False)
    hourly_rate:float=Field(ge=0,le=10000,allow_inf_nan=False)
class Agent(Strict):
    id:str=Field(min_length=1,max_length=64,pattern=r"^[a-zA-Z0-9_-]+$")
    name:str=Field(min_length=1,max_length=100)
    skill:Skill
    enabled:bool=True
class RunInput(Strict):
    text:str=Field(min_length=1,max_length=12000)
    query:str=Field(default="",max_length=500)
    amounts:list[FiniteFloat]=Field(default_factory=list,max_length=100)
    reference_amounts:list[FiniteFloat]=Field(default_factory=list,max_length=100)
    document_ids:list[str]=Field(default_factory=list,max_length=10)
    data_classification:Literal["public","synthetic","internal","restricted"]="synthetic"
class RunCreate(Strict):
    workflow_id:str
    payload:RunInput
class Discovery(Strict):
    title:str=Field(min_length=1,max_length=120)
    department:Department
    description:str=Field(min_length=1,max_length=2500)
    minutes:float=Field(ge=0,le=1440,allow_inf_nan=False)
    monthly_volume:int=Field(ge=0,le=1000000)
class Review(Strict):
    approve:bool
    note:str=Field(min_length=1,max_length=500)
class Schedule(Strict):
    workflow_id:str
    payload:RunInput
    interval_seconds:int=Field(ge=60,le=2592000)
class Feedback(Strict):
    rating:int=Field(ge=1,le=5)
    note:str=Field(default="",max_length=500)
class Document(Strict):
    title:str=Field(min_length=1,max_length=120)
    body:str=Field(min_length=1,max_length=40000)
    classification:Literal["public","synthetic","internal"]="synthetic"
class FileDocument(Strict):
    title:str=Field(min_length=1,max_length=120)
    media_type:Literal["application/pdf","image/png","image/jpeg"]
    data_base64:str=Field(min_length=1,max_length=2800000)
    classification:Literal["public","synthetic"]="synthetic"

class ValueMeasurement(Strict):
    baseline_minutes:float=Field(ge=0,le=10080,allow_inf_nan=False)
    actual_minutes:float=Field(ge=0,le=10080,allow_inf_nan=False)
    hourly_rate:float=Field(ge=0,le=10000,allow_inf_nan=False)
    incremental_cost:float=Field(ge=0,le=1000000,allow_inf_nan=False)
