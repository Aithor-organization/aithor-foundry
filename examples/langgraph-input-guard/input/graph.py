from typing import TypedDict
from langgraph.graph import StateGraph, START, END

class State(TypedDict):
    input: str
    answer: str

def transform(state):
    return {"answer": "RESULT: " + state["input"].upper()}

workflow = StateGraph(State)
workflow.add_node("transform", transform)
workflow.add_edge(START, "transform")
workflow.add_edge("transform", END)
graph = workflow.compile()
