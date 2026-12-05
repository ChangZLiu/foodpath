"""Nutrition Q&A (Nutrition Q&A Module Spec, 2026-11-09): answers "Can I eat this with my diabetes?" from a small
per-question graph pruned to the food -> nutrient tag -> stated condition paths, with at most one LLM call to phrase it.

Everything but phrase.phrase() is deterministic code: classifying the question (text.py), linking foods to FNDDS
(link.py), building and pruning the graph and deciding the verdict (graph.py). The graph is built in memory per question
and never stored or logged: it holds the person's stated conditions."""
