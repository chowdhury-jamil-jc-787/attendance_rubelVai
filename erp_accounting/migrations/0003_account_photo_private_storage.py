"""Record the private storage backend used for Account Information photos.

A06 changes only the Django field state for AccountInformation.photo:
- Keep its existing database column, nullability, and upload path.
- Replace the implicit public/default storage with private, company-scoped
  file storage defined in erp_accounting.models.PrivateAccountPhotoStorage.

This migration does not move any existing files, update database rows, or
implement photo access. Existing public-media photos, if present, require a
separate reviewed migration/copy procedure before they can be served privately.
The storage location must be configured outside publicly served directories.
"""

import erp_accounting.models
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("erp_accounting", "0002_accounting_reference_models"),
    ]

    operations = [
        migrations.AlterField(
            model_name="accountinformation",
            name="photo",
            field=models.ImageField(
                blank=True,
                null=True,
                storage=erp_accounting.models.PrivateAccountPhotoStorage(),
                upload_to=erp_accounting.models.account_photo_upload_path,
            ),
        ),
    ]
