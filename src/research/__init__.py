"""Optional tools for a single connected research server."""


def open_tools(window, node, job=None, path=None):
    from .dialog import ResearchPanel

    dialog = ResearchPanel(window, node, job, path)
    dialog.show()
    return dialog
