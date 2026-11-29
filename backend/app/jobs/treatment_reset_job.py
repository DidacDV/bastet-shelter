import logging
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from app.models.medical.medical_treatment import AnimalTreatment, MedicineStatusEnum, MedicineFrequencyEnum
from app.database import SessionLocal

logger = logging.getLogger(__name__)

FREQUENCY_DAYS = {
    MedicineFrequencyEnum.DAILY: 1,
    MedicineFrequencyEnum.WEEKLY: 7,
    MedicineFrequencyEnum.MONTHLY: 30,
}

def reset_treatments():
    db: Session = SessionLocal()
    try:
        now = datetime.now(timezone.utc)

        treatments = db.query(AnimalTreatment).filter(
            AnimalTreatment.status == MedicineStatusEnum.GIVEN,
        ).all()

        reset_count = 0
        for treatment in treatments:
            frequency_days = FREQUENCY_DAYS.get(treatment.frequency)
            if frequency_days is None:
                continue

            last_updated = treatment.status_updated_at
            if last_updated is None:
                continue

            if last_updated.tzinfo is None:
                last_updated = last_updated.replace(tzinfo=timezone.utc)

            if (now - last_updated).days >= frequency_days:
                treatment.status = MedicineStatusEnum.PENDING
                treatment.status_last_updated_by_id = None
                reset_count += 1

        db.commit()
        logger.info("Treatment reset job finished | checked=%d reset=%d", len(treatments), reset_count)
    except Exception as e:
        db.rollback()
        logger.exception("Treatment reset job failed")
        raise e
    finally:
        db.close()
