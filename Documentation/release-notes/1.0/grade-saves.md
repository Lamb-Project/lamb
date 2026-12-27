# Two teachers who grade the same submission

In **Supervised Assessment**, a teacher who saves a grade from an old screen no longer replaces the grade that another teacher saved meanwhile. The page shows the saved grade next to the teacher's own edit, and the teacher decides.

A new grade below 5 needs its own confirmation when it is saved one by one, as it already did when a teacher confirms a page of proposals. Correcting only the comment of a saved grade does not ask again. A submission without a proposal starts with an empty grade, not with zero.

`POST /grades/{file_submission_id}` accepts `seen`, the final grade that the teacher had on screen, and `acknowledged_failure`. It answers 409 with `grade_changed` or 422 with `failure_not_acknowledged`. Reload the pages that were open during the upgrade.
