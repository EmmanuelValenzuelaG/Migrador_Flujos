"""Grupos de rutas de la aplicación web."""


def register_blueprints(app):
    from . import admin, auth, datasources, flow_comparison, flows, onedrive
    from . import permissions, scheduler, system, workbooks
    from ..preferences import bp as preferences

    for routes in (admin, auth, datasources, flow_comparison, flows, onedrive,
                   permissions, scheduler, system, workbooks):
        app.register_blueprint(routes.bp)
    app.register_blueprint(preferences)
