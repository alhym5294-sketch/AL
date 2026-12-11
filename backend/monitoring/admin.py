"""
Monitoring System Admin
"""
from django.contrib import admin
from .models import TrainedModel, TrainingSession, MonitoringEvent


@admin.register(TrainedModel)
class TrainedModelAdmin(admin.ModelAdmin):
    list_display = ['name', 'version', 'accuracy', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['name', 'version']


@admin.register(TrainingSession)
class TrainingSessionAdmin(admin.ModelAdmin):
    list_display = ['id', 'model', 'status', 'progress', 'started_at', 'completed_at']
    list_filter = ['status', 'started_at']
    search_fields = ['current_stage', 'error_message']
    readonly_fields = ['started_at', 'completed_at']


@admin.register(MonitoringEvent)
class MonitoringEventAdmin(admin.ModelAdmin):
    list_display = ['id', 'model_type', 'status', 'confidence', 'created_at']
    list_filter = ['model_type', 'status', 'created_at']
    search_fields = ['model_type']
    readonly_fields = ['created_at']
    ordering = ['-created_at']
