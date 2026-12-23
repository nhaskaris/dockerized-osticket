from osticket_plugin import on


@on("activity")
def record(event):
    kind = {"login": "sign_ins", "logout": "sign_ins", "viewed": "views"}.get(event.activity.action, "changes")
    if event.settings.get(kind):
        event.activity.write_audit()
