MERGE dbo.dim_cost_type AS tgt
USING (VALUES
  ('FUEL',       N'Fuel'),
  ('TOLLS',      N'Tolls'),
  ('INSURANCE',  N'Insurance'),
  ('FINES',      N'Fines'),
  ('MAINT',      N'Maintenance'),
  ('TAXES',      N'Taxes'),
  ('INSPECT',    N'Inspections'),
  ('ACCIDENT',   N'Accidents')
) AS src(code, name)
ON tgt.cost_type_code = src.code
WHEN NOT MATCHED THEN
  INSERT (cost_type_code, cost_type_name) VALUES (src.code, src.name);
