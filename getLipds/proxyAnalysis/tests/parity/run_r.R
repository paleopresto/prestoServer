# Run presto-recipes' dedup.R on each parity fixture and write its decisions.
#
#   Rscript tests/parity/run_r.R <presto-recipes checkout> [fixtures dir]
#
# Each fixture's tables go into an in-memory DuckDB with the columns dedup.R
# queries (compilations, publications, interpretations), so the R code runs
# unchanged. Writes expected_pairs.csv and expected_pool.csv per fixture, with
# numbers at 17 significant digits.

suppressPackageStartupMessages({library(DBI); library(duckdb); library(jsonlite)})

args <- commandArgs(trailingOnly = TRUE)
if (!length(args)) stop("usage: run_r.R <presto-recipes> [fixtures]")
here <- dirname(normalizePath(sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE))))
fixtures <- if (length(args) > 1) args[2] else file.path(here, "fixtures")
source(file.path(args[1], "pools", "R", "dedup.R"))

rd <- function(dir, f, cls) read.csv(file.path(dir, f), na.strings = "NA", colClasses = cls, stringsAsFactors = FALSE)
fmt <- function(df) {
  for (k in names(df)) if (is.double(df[[k]])) df[[k]] <- ifelse(is.na(df[[k]]), NA, sprintf("%.17g", df[[k]]))
  df
}

for (dir in list.dirs(fixtures, recursive = FALSE)) {
  pool <- rd(dir, "pool.csv", c(TSid = "character", datasetId = "character", tableId = "character",
    variableName = "character", units = "character", proxy = "character", primaryTimeseries = "logical",
    dataSetName = "character", siteName = "character", archiveType = "character", lat = "numeric",
    lon = "numeric", seasonality = "character", n_win = "numeric", span_win = "numeric"))
  points <- rd(dir, "points.csv.gz", c(TSid = "character", year = "numeric", value = "numeric"))
  con <- dbConnect(duckdb(shared_home = FALSE))
  dbWriteTable(con, "compilations", rd(dir, "compilations.csv",
    c(TSid = "character", compilation = "character", inThisCompilation = "logical")))
  dbWriteTable(con, "publications", rd(dir, "publications.csv",
    c(datasetId = "character", year = "integer", doi = "character", title = "character")))
  dbWriteTable(con, "interpretations", rd(dir, "interpretations.csv",
    c(TSid = "character", scope = "character", variable = "character", direction = "character",
      seasonality = "character")))
  prior <- rd(dir, "prior.csv", c(TSid1 = "character", TSid2 = "character", keep1 = "logical",
    keep2 = "logical", decision_type = "character", source = "character"))
  if (!nrow(prior)) prior <- NULL
  o <- read_json(file.path(dir, "options.json"))
  opt <- utils::modifyList(dedup_defaults, o$opt %||% list())
  dd <- dedup_pool(con, pool, points, prior, unlist(o$prefer_units), o$syntheses %||% list(),
                   unlist(o$curated) %||% character(), opt, o$same_site %||% list(), isTRUE(o$prefer_annual))
  dbDisconnect(con, shutdown = TRUE)
  write.csv(fmt(dd$pairs), file.path(dir, "expected_pairs.csv"), row.names = FALSE, na = "NA")
  write.csv(dd$pool[c("TSid", "dedup_keep", "dedup_rule")], file.path(dir, "expected_pool.csv"),
            row.names = FALSE, na = "NA")
  rules <- table(dd$pairs$rule, useNA = "no")
  message(sprintf("%s: %d records, %d pairs (%s); stage 0: %s", basename(dir), nrow(pool), nrow(dd$pairs),
                  paste(names(rules), rules, sep = "=", collapse = " "),
                  paste(names(table(dd$pool$dedup_rule)), table(dd$pool$dedup_rule), sep = "=", collapse = " ")))
}
