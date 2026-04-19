from django.db import models


class Attendance(models.Model):
    id = models.AutoField(primary_key=True)
    enrollid = models.IntegerField()
    name = models.CharField(max_length=255)
    date = models.DateField()
    time = models.TimeField()

    class Meta:
        db_table = 'attendances'
        managed = False

    def __str__(self):
        return f"{self.name} - {self.date} {self.time}"