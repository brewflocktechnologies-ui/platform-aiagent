"""Certification: what has been proven about the platform and about each agent, control by control.

A control names its evidence (tests, live checks of `tasks.py`, probes, a person's attestation). The engine
runs the evidence a profile allows, once, and reads each control's status off the results. It adds no check
of its own to what the tests and live checks already prove, and it never reports as passed what did not run.

    catalogue   controls, profiles, the manifest of an agent or of the platform
    runners     how each kind of evidence is run and read
    policy      statuses, waivers, the verdict of a run and the level reached
    lifecycle   what an agent was certified as, and whether that still holds
    report      JSON, Markdown and HTML
    engine      one run, start to end
"""
