"""Links from note Markdown to project items (#615).

Pure, Qt-free logic so it can be unit tested and reused headlessly: building and
parsing item links, resolving them against a project, listing the items a link
can point at, and rewriting the links in rendered note HTML.
"""
