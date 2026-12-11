"""
Monitoring System Models
"""
from django.db import models


class TrainedModel(models.Model):
    """Store information about trained AI models"""
    name = models.CharField(max_length=200)
    version = models.CharField(max_length=50)
    accuracy = models.FloatField()
    model_path = models.CharField(max_length=500)
    training_log_path = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'نموذج مدرب'
        verbose_name_plural = 'النماذج المدربة'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} v{self.version} ({self.accuracy}%)'


class TrainingSession(models.Model):
    """Track training sessions"""
    STATUS_CHOICES = [
        ('pending', 'قيد الانتظار'),
        ('running', 'جاري التدريب'),
        ('completed', 'مكتمل'),
        ('failed', 'فشل'),
        ('stopped', 'متوقف'),
    ]

    model = models.ForeignKey(TrainedModel, on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    progress = models.IntegerField(default=0)
    current_stage = models.CharField(max_length=200, blank=True)
    error_message = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'جلسة تدريب'
        verbose_name_plural = 'جلسات التدريب'
        ordering = ['-started_at']

    def __str__(self):
        return f'Training session {self.id} - {self.get_status_display()}'


class MonitoringEvent(models.Model):
    """One inference event — the monitoring system's activity report.

    Every /predict/ call logs what the models saw (detections summary),
    who was recognized by face (registered in the system or not), and
    whether the frame was normal/abnormal. This is the audit trail the
    dashboard's events list renders.
    """

    class Status(models.TextChoices):
        NORMAL = 'normal', 'طبيعي'
        ABNORMAL = 'abnormal', 'غير طبيعي'
        ERROR = 'error', 'خطأ'

    model_type = models.CharField('نوع المراقبة', max_length=20, db_index=True)
    status = models.CharField('الحالة', max_length=10, choices=Status.choices,
                              default=Status.NORMAL, db_index=True)
    detections = models.JSONField('الكشوفات', default=list, blank=True)
    persons = models.JSONField('الأشخاص', default=list, blank=True)
    face_detected = models.BooleanField('وجه مكتشف', default=False)
    user = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='monitoring_events', verbose_name='المستخدم')
    confidence = models.FloatField('أعلى ثقة', null=True, blank=True)
    created_at = models.DateTimeField('الوقت', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'حدث مراقبة'
        verbose_name_plural = 'أحداث المراقبة'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['-created_at'])]

    def __str__(self):
        return f'{self.model_type} - {self.status} @ {self.created_at:%H:%M:%S}'
