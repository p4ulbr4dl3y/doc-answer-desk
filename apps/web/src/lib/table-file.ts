/**
 * Taking a table off the page as a file.
 *
 * Two files, two readers: CSV is the raw export a script reads, and `.xlsx` is the one a
 * person sums a column in. The sheet is named after the table it came from, so a document of
 * ten tables does not land ten files called `таблица.xlsx` in one folder.
 *
 * The bytes are written elsewhere (`lib/table.ts`, `lib/xlsx.ts`); this is only the act of
 * handing them to the browser, and the name the file gets.
 */
import type { TableRow } from './document'
import { saveAs } from './download'
import { toCsv } from './table'
import { sheetName, xlsxBlob } from './xlsx'

/** The table as a file for a script: the format every spreadsheet also opens. */
export function downloadCsv(rows: readonly TableRow[]): void {
  saveAs(new Blob([toCsv(rows)], { type: 'text/csv;charset=utf-8' }), 'таблица.csv')
}

/** The table as a workbook Excel opens without a repair dialog (ADR-0100). */
export function downloadXlsx(rows: readonly TableRow[], name: string, header: boolean): void {
  saveAs(xlsxBlob(rows, { header }), `${sheetName(name)}.xlsx`)
}
