from django.apps import AppConfig


class TeamProjectConfig(AppConfig):
    name = 'team_project'

    def ready(self):
        from . import signals  # noqa: F401  シグナルを登録する
