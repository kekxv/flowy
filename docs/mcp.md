# Flowy MCP access

Create a personal MCP access token from **Profile → AI / MCP access tokens**. The token is shown once. Store it in the AI client's secret store and revoke it from the profile page if it is exposed or no longer needed.

Configure an MCP client with the Flowy server's `/api/v1/mcp` URL and send the token as `Authorization: Bearer <token>`. The endpoint uses stateless MCP Streamable HTTP JSON requests.

Available read-only tools:

- `search_wiki` and `list_wiki` search/list wiki pages visible to the token owner; search includes page body text.
- `read_wiki` returns the full Markdown content of a visible page.
- `search_issues` searches bugs and feature requests. Set `issue_type` to `feature` to list/search requirements.
- `read_issue` returns an issue or feature request by ID.

Tokens inherit the owner's wiki visibility, including owned, public, and collaborated pages. They cannot create or modify Flowy records.
