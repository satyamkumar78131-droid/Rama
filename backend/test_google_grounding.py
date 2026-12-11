import unittest
from unittest.mock import Mock

from google_grounding import GeminiGroundedSearch, extract_grounding_response


class GroundingTests(unittest.TestCase):
    def test_extracts_interactions_answer_citations_and_queries(self):
        response = {
            "output_text": "Python is a programming language.",
            "steps": [
                {"type": "google_search_call", "arguments": {"queries": ["Python language"]}},
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": "Python is a programming language.",
                            "annotations": [
                                {
                                    "type": "url_citation",
                                    "url": "https://www.python.org/",
                                    "title": "Python.org",
                                    "start_index": 0,
                                    "end_index": 6,
                                }
                            ],
                        }
                    ],
                },
            ],
        }
        result = extract_grounding_response(response)
        self.assertEqual(result["answer"], "Python is a programming language.")
        self.assertEqual(result["search_queries"], ["Python language"])
        self.assertEqual(result["sources"][0]["url"], "https://www.python.org/")

    def test_mocked_interactions_client_returns_grounded_result(self):
        client = Mock()
        client.interactions.create.return_value = {
            "output_text": "Grounded answer",
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": "Grounded answer",
                            "annotations": [
                                {"type": "url_citation", "url": "https://example.com", "title": "Example"}
                            ],
                        }
                    ],
                }
            ],
        }
        result = GeminiGroundedSearch(client=client, models=("gemini-test",)).search("test")
        self.assertEqual(result["answer"], "Grounded answer")
        self.assertEqual(result["sources"][0]["source"], "example.com")
        client.interactions.create.assert_called_once_with(
            model="gemini-test", input="test", tools=[{"type": "google_search"}]
        )


if __name__ == "__main__":
    unittest.main()
