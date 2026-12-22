from osticket_plugin import on


@on("activity")
def record(event):
    signing = event.activity.action in ("login", "logout")
    if event.settings.get("sign_ins" if signing else "changes"):
        event.activity.write_audit()
