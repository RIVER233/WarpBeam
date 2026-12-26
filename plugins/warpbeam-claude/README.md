# WarpBeam local reader · review build

Includes the graph skill and a read-only stdio launcher. The Python environment used by Claude Code must already contain the official [v0.2.0 wheel](https://github.com/RIVER233/WarpBeam/releases/tag/v0.2.0). Requires Python 3.11–3.13 with SQLite FTS5 on PATH as python. This bundle never creates a grant. Use one scoped reader per client.

Install the published wheel in a dedicated virtual environment. Activate that environment before launching Claude Code so the plugin can use its Python interpreter. Isolated Python ignores user site-packages.

~~~sh
python -m pip install "https://github.com/RIVER233/WarpBeam/releases/download/v0.2.0/warpbeam-0.2.0-py3-none-any.whl#sha256=880cf53c5622f1c91cf50b741f49b91dcd5a5bbb88d69de67b586976b3ea617e"
python -I -c "from importlib.metadata import version; print(version('warpbeam'))"
~~~

1. With the WarpBeam CLI installed, follow the [setup guide](https://github.com/RIVER233/WarpBeam/blob/main/docs/setup.md) to prepare a library. Create a short-lived reader for a permitted document using
   ~~~sh
   warpbeam --home ABSOLUTE_LIBRARY agent connect HOST_NAME --domain papers --doc DOC_ID --graph
   ~~~
   Substitute the real absolute path, a unique host name and one permitted document ID. Keep the returned profile ID local. Do not copy the content of the profile file.
2. Use Claude Code plugin settings to enter the library path and the returned profile ID. For a local preview use claude --plugin-dir PATH_TO_EXTRACTED_FOLDER.
3. Check list_documents and request a graph using the warpbeam-canvas skill. If the profile expires, create another reader and update the settings. Disable the plugin and run warpbeam --home ABSOLUTE_LIBRARY agent disconnect PROFILE to revoke that reader.
4. The host may send retrieved text to its configured model. Grant access only to content permitted for that use. No library, token, profile, automatic setup or hosted service is included.

[Source and support](https://github.com/RIVER233/WarpBeam) · Apache-2.0. Plugin archive generated for review. No marketplace approval is implied.
