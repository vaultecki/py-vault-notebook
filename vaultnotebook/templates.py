# Copyright 2025-2026 ecki
# SPDX-License-Identifier: Apache-2.0

"""Content of new pages."""

import datetime


def get_template(name: str, title: str) -> str:
    """Return the content of a new page.

    Args:
        name: Template name: empty, meeting, project, person or howto
        title: Title of the page

    Returns:
        AsciiDoc text, the empty template if the name is unknown
    """
    today = datetime.date.today().isoformat()

    templates = {
        "empty": f"== {title}\n\n",
        "meeting": f"""= Meeting: {title}
:date: {today}
:attendees: 

== Agenda

* 
* 

== Discussion



== Decisions

* 

== Next steps

* [ ] 
* [ ] 

== Notes

""",
        "project": f"""= Project: {title}
:date: {today}
:status: Planning
:owner: 

== Overview

Short description of the project.

== Goals

* 
* 

== Stakeholder

* 
* 

== Schedule

|===
|Phase |Start |End |Status

|Planning
|{today}
|
|In progress

|Implementation
|
|
|Planned

|Completion
|
|
|Planned
|===

== Resources

* 

== Risks

* 

== Links

* 

""",
        "person": f"""= Person: {title}

== Contact

* Email: 
* Phone: 
* Position: 

== Notes



== Meetings

* link:meetings/[Meeting notes]

== Projects

* 

""",
        "howto": f"""= How-to: {title}
:date: {today}

== Overview

Short description of what this how-to explains.

== Requirements

* 
* 

== Step by step

=== Step 1: 

Description...

[source,bash]
----
# Commands go here
----

=== Step 2: 

Description...

== Troubleshooting

=== Problem: 

Solution:

== See also

* 

""",
    }

    return templates.get(name, templates["empty"])
