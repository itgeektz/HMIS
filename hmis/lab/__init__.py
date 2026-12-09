"""HMIS laboratory workflow (spec: Laboratory Module Issues and Enhancement Specification, rev 3).

requests -> samples (sample number series) -> reception -> lab tests (Lab Test Number series).
Rules live in hmis.engine.lab; this package applies them to Frappe documents.
"""
