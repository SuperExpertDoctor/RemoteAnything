"""Optional tools for a single connected research server."""


def open_tools(window, node, job=None, path=None):
    from .dialog import ResearchDialog

    dialog = ResearchDialog(window, node, job, path)
    dialog.show()
    return dialog
