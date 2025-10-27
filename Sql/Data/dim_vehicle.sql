
INSERT INTO JAT_FM_ORBCOM_FORECAST.[dbo].[dim_vehicle]
           ([vehicle_key]
           ,[purchase_year]
           ,[manufacture_year]
           ,[vehicle_type]
           ,[cost_center]
           ,[fuel]
           ,[model]
           ,[brand]
           ,[in_service_date]
           ,[out_service_date]
           ,[created_on]
		   ,[current_kms])
select  
	vehicle.ID AS Id,
	ISNULL(YEAR(Vehicle.PlateDate),Vehicle.[Year]) AS PurchaseYear,
	vehicle.[Year] AS ManufatureYear,
	ISNULL(vehicleType.Name, 'N/A') AS VehicleType,
	ISNULL(cc.Code, 'N/A') AS CostCenter,
	ISNULL(fuelType.Name, 'N/A') AS Fuel,
	ISNULL(vehicleModel.Name, 'N/A') AS Model,
	ISNULL(vehicleBrand.Name, 'N/A') AS Brand,
	vehicle.CreatedOn AS InServiceDate,
	null,
	vehicle.CreatedOn AS CreatedOn,
	(SELECT TOP 1 kms 
		FROM JAT_FM_ORB_AI.dbo.FM_FLEET_MILEAGE m
		WHERE m.FleetId = vehicle.ID
		AND IsDeleted = 0
		ORDER BY Data desc)
from [JAT_FM_ORB_AI].dbo.FM_FLEET vehicle
LEFT JOIN [JAT_FM_ORB_AI].dbo.CORE_COST_CENTERS cc
	ON vehicle.ID = cc.ID
LEFT JOIN [JAT_FM_ORB_AI].dbo.CORE_VEHICLE_FUEL_TYPE fuelType
	ON vehicle.FuelTypeId = fuelType.ID
LEFT JOIN [JAT_FM_ORB_AI].dbo.CORE_VEHICLE_MODELS vehicleModel
	ON vehicle.VehicleModelId = vehicleModel.ID
LEFT JOIN [JAT_FM_ORB_AI].dbo.CORE_VEHICLE_BRANDS vehicleBrand
	ON vehicleModel.BrandId = vehicleBrand.ID
LEFT JOIN [JAT_FM_ORB_AI].dbo.CORE_VEHICLE_TYPE vehicleType
	ON vehicle.TypeId = vehicleType.ID