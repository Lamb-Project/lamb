"""A document goes to a library, then to a knowledge base that answers from it. Maps to creator_flow.spec.js.

The organization needs a provider with an embedding model.
"""

from pathlib import Path

import pytest

from helpers.cli_runner import LambCLI


class TestCreatorFlowKB:
    """Sequential tests from the import to the answer."""

    library_id: str = ""
    kb_id: str = ""

    def test_import_a_file(self, cli: LambCLI, timestamp: str, fixture_file_path: Path):
        """Create a library and upload the ikasiker_fixture.txt file."""
        result = cli.run_json("library", "create", f"cli_library_{timestamp}")
        result.assert_success()
        TestCreatorFlowKB.library_id = result.json["id"]
        cli.run("library", "upload", self.library_id, str(fixture_file_path)).assert_success()

    def test_create_kb(self, cli: LambCLI, timestamp: str):
        """Create an empty knowledge base."""
        result = cli.run_json("kb", "create", f"cli_kb_{timestamp}", "-d", "CLI E2E knowledge base")
        result.assert_success()
        TestCreatorFlowKB.kb_id = result.json["id"]
        assert result.json["legacy"] is False

    @pytest.mark.slow
    def test_add_and_query(self, cli: LambCLI):
        """Its passages answer once the document is ready."""
        assert self.library_id and self.kb_id, "Library or KB not created"
        cli.run("kb", "add", self.kb_id, self.library_id, "--all", "--wait").assert_success()
        result = cli.run_json("kb", "documents", self.kb_id)
        result.assert_success()
        assert [row["status"] for row in result.json] == ["ready"]
        result = cli.run_json("kb", "query", self.kb_id, "Cuantas becas Ikasiker se convocan?")
        result.assert_success()
        data = result.json
        assert data if isinstance(data, list) else data["results"], "Query should return at least one result"

    def test_delete_kb_keeps_the_document(self, cli: LambCLI):
        """Deleting the knowledge base leaves the library alone."""
        assert self.kb_id, "KB not created"
        result = cli.run("kb", "delete", self.kb_id, "--confirm")
        result.assert_success()
        result.assert_stderr_contains("deleted")
        items = cli.run_json("library", "items", self.library_id)
        items.assert_success()
        assert items.json
        cli.run("library", "delete", self.library_id, "--confirm").assert_success()
