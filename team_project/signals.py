from django.conf import settings
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone

from .models import HelpRequest


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def reopen_requests(sender, instance, **kwargs):
    """学生のアカウントが消えるとき、引き受けていた依頼を募集中に戻す

    戻さないと、だれも来ないのに「引き受け済み」のまま残ってしまう。
    """
    HelpRequest.objects.filter(helper=instance, status=HelpRequest.Status.ACCEPTED).update(
        status=HelpRequest.Status.OPEN, helper=None, helper_released_at=timezone.now(),
        checked_in_at=None, checked_out_at=None)
