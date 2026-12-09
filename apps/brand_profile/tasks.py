"""Background jobs of the brand profile."""

import logging

from background_task import background

logger = logging.getLogger(__name__)

# A reminder goes out once per review, so the sweep only decides how soon after
# the due date it arrives; daily is soon enough for a 90-day interval.
REVIEW_REMINDER_INTERVAL_SECONDS = 24 * 60 * 60


@background(schedule=0)
def send_brand_profile_review_reminders():
    from apps.brand_profile.services import send_review_reminders

    sent = send_review_reminders()
    if sent:
        logger.info("Sent %d brand profile review reminders", sent)
