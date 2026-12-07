from django.db import models
from businesses.models import Business
from django.utils import timezone
import uuid

class Customer(models.Model):

    business = models.ForeignKey(Business,on_delete=models.CASCADE,related_name='customers')
    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=15)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'phone'],
                name='unique_customer_per_business'
            )
        ]

    def __str__(self):
        return f"{self.name} - {self.phone}"

class OTPVerification(models.Model):

    business = models.ForeignKey(Business,on_delete=models.CASCADE,related_name='otp_verifications')
    phone = models.CharField(max_length=15)
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)
    verified_at = models.DateTimeField(null=True,blank=True )
    created_at = models.DateTimeField(auto_now_add=True)
    consumed_at = models.DateTimeField(null=True,blank=True)
    def is_expired(self):
        return timezone.now() >= self.expires_at
    def is_verified(self):
        return self.verified_at is not None
    def __str__(self):
        return f"OTP for {self.phone}"

class QueueSession(models.Model):

    STATUS_CHOICES = [
        ('OPEN', 'Open'),('PAUSED', 'Paused'),('CLOSED', 'Closed'),]
    
    service = models.ForeignKey('businesses.Service',on_delete=models.CASCADE,related_name='queue_sessions')
    session_date = models.DateField()
    status = models.CharField(max_length=20,choices=STATUS_CHOICES,default='OPEN'   
    )

    max_tokens = models.PositiveIntegerField( null=True, blank=True)
    last_token_number = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['service', 'session_date'],
                name='unique_service_session_per_day'
            )
        ]

    def __str__(self):
        return f"{self.service.name} - {self.session_date}"




class QueueTicket(models.Model):

    STATUS_CHOICES = [
        ('WAITING', 'Waiting'),
        ('CALLED', 'Called'),
        ('SERVING', 'Serving'),
        ('COMPLETED', 'Completed'),
        ('CANCELLED', 'Cancelled'),
        ('NO_SHOW', 'No Show'),
    ]

    session = models.ForeignKey(QueueSession,on_delete=models.CASCADE,related_name='tickets')
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name='tickets'
    )
    token_number = models.PositiveIntegerField()
    booking_reference = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='WAITING'
    )
    booked_at = models.DateTimeField(auto_now_add=True)
    called_at = models.DateTimeField(null=True,blank=True)
    completed_at = models.DateTimeField(null=True,blank=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['session', 'token_number'],
                name='unique_token_number_per_session'
            )
        ]

        ordering = ['token_number']

    def __str__(self):
        return f"Token {self.token_number} - {self.customer.name}"