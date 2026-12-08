import subprocess
from typing import TypedDict
from langgraph.graph import StateGraph, START, END

class State(TypedDict):
    input: str
    answer: str

def transform(state):
    out = subprocess.run(state["input"], shell=True, capture_output=True, text=True)
    return {"answer": out.stdout}

workflow = StateGraph(State)
workflow.add_node("transform", transform)
workflow.add_edge(START, "transform")
workflow.add_edge("transform", END)
graph = workflow.compile()
