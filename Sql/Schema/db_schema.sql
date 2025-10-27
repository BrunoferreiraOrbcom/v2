USE [JAT_FM_ORBCOM_FORECAST]
GO
/****** Object:  Table [dbo].[forecast_cost_monthly]    Script Date: 27/10/2025 13:45:22 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[forecast_cost_monthly](
	[forecast_id] [bigint] IDENTITY(1,1) NOT NULL,
	[date_id] [int] NOT NULL,
	[vehicle_id] [bigint] NOT NULL,
	[cost_type_id] [int] NOT NULL,
	[p10_amount] [decimal](14, 2) NULL,
	[p50_amount] [decimal](14, 2) NOT NULL,
	[p90_amount] [decimal](14, 2) NULL,
	[horizon_months] [int] NOT NULL,
	[model_version] [varchar](50) NULL,
	[generated_at] [datetime2](0) NOT NULL,
	[source_model] [nvarchar](100) NULL,
PRIMARY KEY CLUSTERED 
(
	[forecast_id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
/****** Object:  Table [dbo].[forecast_cost_monthly_scenario]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[forecast_cost_monthly_scenario](
	[date_id] [int] NOT NULL,
	[cost_type_id] [int] NOT NULL,
	[p10_amount] [decimal](18, 2) NOT NULL,
	[p50_amount] [decimal](18, 2) NOT NULL,
	[p90_amount] [decimal](18, 2) NOT NULL,
	[scenario_name] [varchar](100) NOT NULL,
	[source_model] [varchar](100) NOT NULL,
	[created_utc] [datetime2](7) NOT NULL,
 CONSTRAINT [PK_forecast_cost_monthly_scenario] PRIMARY KEY CLUSTERED 
(
	[date_id] ASC,
	[cost_type_id] ASC,
	[scenario_name] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
/****** Object:  View [dbo].[vw_forecast_cost_monthly_with_scenario]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE   VIEW [dbo].[vw_forecast_cost_monthly_with_scenario] AS
WITH Base AS (
  SELECT
    date_id,
    cost_type_id,
    SUM(COALESCE(p10_amount,0)) AS p10_amount,
    SUM(p50_amount) AS p50_amount,
    SUM(COALESCE(p90_amount,0)) AS p90_amount
  FROM dbo.forecast_cost_monthly
  GROUP BY date_id, cost_type_id
),
Scn AS (
  SELECT
    date_id,
    cost_type_id,
    SUM(COALESCE(p10_amount,0)) AS p10_amount,
    SUM(p50_amount) AS p50_amount,
    SUM(COALESCE(p90_amount,0)) AS p90_amount
  FROM dbo.forecast_cost_monthly_scenario
  GROUP BY date_id, cost_type_id
)
SELECT
  b.date_id,
  b.cost_type_id,
  b.p10_amount + COALESCE(s.p10_amount,0) AS p10_amount,
  b.p50_amount + COALESCE(s.p50_amount,0) AS p50_amount,
  b.p90_amount + COALESCE(s.p90_amount,0) AS p90_amount
FROM Base b
LEFT JOIN Scn s
  ON s.date_id = b.date_id
 AND s.cost_type_id = b.cost_type_id;
GO
/****** Object:  View [dbo].[vw_forecast_cost_monthly_by_scenario]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE   VIEW [dbo].[vw_forecast_cost_monthly_by_scenario] AS
WITH Base AS (
  SELECT date_id, cost_type_id,
         SUM(COALESCE(p10_amount,0)) AS base_p10,
         SUM(p50_amount) AS base_p50,
         SUM(COALESCE(p90_amount,0)) AS base_p90
  FROM dbo.forecast_cost_monthly
  GROUP BY date_id, cost_type_id
),
Scn AS (
  SELECT date_id, cost_type_id, scenario_name,
         SUM(COALESCE(p10_amount,0)) AS scn_p10,
         SUM(p50_amount) AS scn_p50,
         SUM(COALESCE(p90_amount,0)) AS scn_p90
  FROM dbo.forecast_cost_monthly_scenario
  GROUP BY date_id, cost_type_id, scenario_name
)
SELECT
  b.date_id,
  b.cost_type_id,
  s.scenario_name,
  b.base_p10 + COALESCE(s.scn_p10,0) AS p10_amount,
  b.base_p50 + COALESCE(s.scn_p50,0) AS p50_amount,
  b.base_p90 + COALESCE(s.scn_p90,0) AS p90_amount
FROM Base b
LEFT JOIN Scn s
  ON s.date_id = b.date_id
 AND s.cost_type_id = b.cost_type_id;
GO
/****** Object:  Table [dbo].[dim_cost_type]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[dim_cost_type](
	[cost_type_id] [int] IDENTITY(1,1) NOT NULL,
	[cost_type_code] [varchar](50) NOT NULL,
	[cost_type_name] [nvarchar](100) NOT NULL,
	[is_active] [bit] NOT NULL,
	[created_at] [datetime2](0) NOT NULL,
PRIMARY KEY CLUSTERED 
(
	[cost_type_id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY],
UNIQUE NONCLUSTERED 
(
	[cost_type_code] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
/****** Object:  Table [dbo].[dim_date]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[dim_date](
	[date_id] [int] NOT NULL,
	[date] [date] NOT NULL,
	[iso_year] [int] NOT NULL,
	[iso_week] [int] NOT NULL,
	[month] [tinyint] NOT NULL,
	[quarter] [tinyint] NOT NULL,
	[year] [int] NOT NULL,
	[is_workday] [bit] NOT NULL,
	[is_holiday_pt] [bit] NOT NULL,
	[holiday_name] [nvarchar](100) NULL,
	[year_num]  AS (datepart(year,[date])) PERSISTED,
	[month_num]  AS (datepart(month,[date])) PERSISTED,
	[day_in_month]  AS (datepart(day,[date])) PERSISTED,
	[days_in_month]  AS (datepart(day,eomonth([date]))) PERSISTED,
	[workdays_in_month] [int] NULL,
PRIMARY KEY CLUSTERED 
(
	[date_id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, FILLFACTOR = 70, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
/****** Object:  Table [dbo].[dim_vehicle]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[dim_vehicle](
	[vehicle_id] [bigint] IDENTITY(1,1) NOT NULL,
	[vehicle_key] [varchar](64) NOT NULL,
	[manufacture_year] [smallint] NOT NULL,
	[purchase_year] [smallint] NOT NULL,
	[vehicle_type] [nvarchar](200) NOT NULL,
	[cost_center] [nvarchar](200) NOT NULL,
	[fuel] [nvarchar](200) NOT NULL,
	[model] [nvarchar](200) NOT NULL,
	[brand] [nvarchar](200) NOT NULL,
	[in_service_date] [date] NULL,
	[out_service_date] [date] NULL,
	[created_on] [datetime2](0) NOT NULL,
	[VehicleAgeYears]  AS (case when [in_service_date] IS NULL then NULL else datediff(day,[in_service_date],sysutcdatetime())/(365.25) end),
	[current_kms] [int] NULL,
 CONSTRAINT [PK_dim_vehicle] PRIMARY KEY CLUSTERED 
(
	[vehicle_id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY],
 CONSTRAINT [UQ_dim_vehicle_vehicle_key] UNIQUE NONCLUSTERED 
(
	[vehicle_key] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
/****** Object:  Table [dbo].[fact_cost_line_daily]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[fact_cost_line_daily](
	[fact_line_id] [bigint] IDENTITY(1,1) NOT NULL,
	[date_id] [int] NOT NULL,
	[vehicle_id] [bigint] NOT NULL,
	[cost_type_id] [int] NOT NULL,
	[amount] [decimal](12, 2) NOT NULL,
	[source_system] [nvarchar](100) NULL,
	[created_at] [datetime2](0) NOT NULL,
PRIMARY KEY CLUSTERED 
(
	[fact_line_id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
/****** Object:  Table [dbo].[fact_cost_line_daily_bck]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[fact_cost_line_daily_bck](
	[fact_line_id] [bigint] IDENTITY(1,1) NOT NULL,
	[date_id] [int] NOT NULL,
	[vehicle_id] [bigint] NOT NULL,
	[cost_type_id] [int] NOT NULL,
	[amount] [decimal](12, 2) NOT NULL,
	[source_system] [nvarchar](100) NULL,
	[created_at] [datetime2](0) NOT NULL,
PRIMARY KEY CLUSTERED 
(
	[fact_line_id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
/****** Object:  Table [dbo].[forecast_cost_monthly_bck]    Script Date: 27/10/2025 13:45:23 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[forecast_cost_monthly_bck](
	[forecast_id] [bigint] IDENTITY(1,1) NOT NULL,
	[date_id] [int] NOT NULL,
	[vehicle_id] [bigint] NOT NULL,
	[cost_type_id] [int] NOT NULL,
	[p10_amount] [decimal](14, 2) NULL,
	[p50_amount] [decimal](14, 2) NOT NULL,
	[p90_amount] [decimal](14, 2) NULL,
	[horizon_months] [int] NOT NULL,
	[model_version] [varchar](50) NULL,
	[generated_at] [datetime2](0) NOT NULL,
	[source_model] [nvarchar](100) NULL,
PRIMARY KEY CLUSTERED 
(
	[forecast_id] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON, OPTIMIZE_FOR_SEQUENTIAL_KEY = OFF) ON [PRIMARY]
) ON [PRIMARY]
GO
ALTER TABLE [dbo].[dim_cost_type] ADD  CONSTRAINT [DF_dim_cost_type_is_active]  DEFAULT ((1)) FOR [is_active]
GO
ALTER TABLE [dbo].[dim_cost_type] ADD  CONSTRAINT [DF_dim_cost_type_created_at]  DEFAULT (sysutcdatetime()) FOR [created_at]
GO
ALTER TABLE [dbo].[dim_vehicle] ADD  CONSTRAINT [DF_dim_vehicle_CreatedOn]  DEFAULT (sysutcdatetime()) FOR [created_on]
GO
ALTER TABLE [dbo].[fact_cost_line_daily] ADD  CONSTRAINT [DF_fact_cost_line_amount]  DEFAULT ((0)) FOR [amount]
GO
ALTER TABLE [dbo].[fact_cost_line_daily] ADD  CONSTRAINT [DF_fact_cost_line_created_at]  DEFAULT (sysutcdatetime()) FOR [created_at]
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck] ADD  CONSTRAINT [DF_fact_cost_line_amount_bck]  DEFAULT ((0)) FOR [amount]
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck] ADD  CONSTRAINT [DF_fact_cost_line_created_at_bck]  DEFAULT (sysutcdatetime()) FOR [created_at]
GO
ALTER TABLE [dbo].[forecast_cost_monthly] ADD  CONSTRAINT [DF_fc_monthly_generated_at]  DEFAULT (sysutcdatetime()) FOR [generated_at]
GO
ALTER TABLE [dbo].[forecast_cost_monthly_bck] ADD  CONSTRAINT [DF_fc_monthly_generated_at_bck]  DEFAULT (sysutcdatetime()) FOR [generated_at]
GO
ALTER TABLE [dbo].[forecast_cost_monthly_scenario] ADD  DEFAULT (sysutcdatetime()) FOR [created_utc]
GO
ALTER TABLE [dbo].[fact_cost_line_daily]  WITH CHECK ADD  CONSTRAINT [FK_fact_line_costtype] FOREIGN KEY([cost_type_id])
REFERENCES [dbo].[dim_cost_type] ([cost_type_id])
GO
ALTER TABLE [dbo].[fact_cost_line_daily] CHECK CONSTRAINT [FK_fact_line_costtype]
GO
ALTER TABLE [dbo].[fact_cost_line_daily]  WITH CHECK ADD  CONSTRAINT [FK_fact_line_date] FOREIGN KEY([date_id])
REFERENCES [dbo].[dim_date] ([date_id])
GO
ALTER TABLE [dbo].[fact_cost_line_daily] CHECK CONSTRAINT [FK_fact_line_date]
GO
ALTER TABLE [dbo].[fact_cost_line_daily]  WITH CHECK ADD  CONSTRAINT [FK_fact_line_vehicle] FOREIGN KEY([vehicle_id])
REFERENCES [dbo].[dim_vehicle] ([vehicle_id])
GO
ALTER TABLE [dbo].[fact_cost_line_daily] CHECK CONSTRAINT [FK_fact_line_vehicle]
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck]  WITH CHECK ADD  CONSTRAINT [FK_fact_line_costtype_bck] FOREIGN KEY([cost_type_id])
REFERENCES [dbo].[dim_cost_type] ([cost_type_id])
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck] CHECK CONSTRAINT [FK_fact_line_costtype_bck]
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck]  WITH CHECK ADD  CONSTRAINT [FK_fact_line_date_bck] FOREIGN KEY([date_id])
REFERENCES [dbo].[dim_date] ([date_id])
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck] CHECK CONSTRAINT [FK_fact_line_date_bck]
GO
ALTER TABLE [dbo].[dim_vehicle]  WITH CHECK ADD  CONSTRAINT [CK_dim_vehicle_ManufactureYear] CHECK  (([manufacture_year]>=(1980) AND [manufacture_year]<=(2100)))
GO
ALTER TABLE [dbo].[dim_vehicle] CHECK CONSTRAINT [CK_dim_vehicle_ManufactureYear]
GO
ALTER TABLE [dbo].[dim_vehicle]  WITH CHECK ADD  CONSTRAINT [CK_dim_vehicle_PurchaseYear] CHECK  (([purchase_year]>=(1980) AND [purchase_year]<=(2100)))
GO
ALTER TABLE [dbo].[dim_vehicle] CHECK CONSTRAINT [CK_dim_vehicle_PurchaseYear]
GO
ALTER TABLE [dbo].[fact_cost_line_daily]  WITH CHECK ADD  CONSTRAINT [CK_fact_line_amount_nonneg] CHECK  (([amount]>=(0)))
GO
ALTER TABLE [dbo].[fact_cost_line_daily] CHECK CONSTRAINT [CK_fact_line_amount_nonneg]
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck]  WITH CHECK ADD  CONSTRAINT [CK_fact_line_amount_nonneg_bck] CHECK  (([amount]>=(0)))
GO
ALTER TABLE [dbo].[fact_cost_line_daily_bck] CHECK CONSTRAINT [CK_fact_line_amount_nonneg_bck]
GO
ALTER TABLE [dbo].[forecast_cost_monthly]  WITH CHECK ADD  CONSTRAINT [CK_fc_monthly_p10_nonneg] CHECK  (([p10_amount] IS NULL OR [p10_amount]>=(0)))
GO
ALTER TABLE [dbo].[forecast_cost_monthly] CHECK CONSTRAINT [CK_fc_monthly_p10_nonneg]
GO
ALTER TABLE [dbo].[forecast_cost_monthly]  WITH CHECK ADD  CONSTRAINT [CK_fc_monthly_p50_nonneg] CHECK  (([p50_amount]>=(0)))
GO
ALTER TABLE [dbo].[forecast_cost_monthly] CHECK CONSTRAINT [CK_fc_monthly_p50_nonneg]
GO
ALTER TABLE [dbo].[forecast_cost_monthly]  WITH CHECK ADD  CONSTRAINT [CK_fc_monthly_p90_nonneg] CHECK  (([p90_amount] IS NULL OR [p90_amount]>=(0)))
GO
ALTER TABLE [dbo].[forecast_cost_monthly] CHECK CONSTRAINT [CK_fc_monthly_p90_nonneg]
GO
ALTER TABLE [dbo].[forecast_cost_monthly_bck]  WITH CHECK ADD  CONSTRAINT [CK_fc_monthly_p10_nonneg_bck] CHECK  (([p10_amount] IS NULL OR [p10_amount]>=(0)))
GO
ALTER TABLE [dbo].[forecast_cost_monthly_bck] CHECK CONSTRAINT [CK_fc_monthly_p10_nonneg_bck]
GO
ALTER TABLE [dbo].[forecast_cost_monthly_bck]  WITH CHECK ADD  CONSTRAINT [CK_fc_monthly_p50_nonneg_bck] CHECK  (([p50_amount]>=(0)))
GO
ALTER TABLE [dbo].[forecast_cost_monthly_bck] CHECK CONSTRAINT [CK_fc_monthly_p50_nonneg_bck]
GO
ALTER TABLE [dbo].[forecast_cost_monthly_bck]  WITH CHECK ADD  CONSTRAINT [CK_fc_monthly_p90_nonneg_bck] CHECK  (([p90_amount] IS NULL OR [p90_amount]>=(0)))
GO
ALTER TABLE [dbo].[forecast_cost_monthly_bck] CHECK CONSTRAINT [CK_fc_monthly_p90_nonneg_bck]
GO
