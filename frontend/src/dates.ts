import dayjs, { Dayjs } from "dayjs";

/** The API and form state use "YYYY-MM-DD" strings; antd's DatePicker uses Dayjs values. These convert between them. */
export const toDay = (value: string): Dayjs | null => (value ? dayjs(value) : null);
export const fromDay = (value: Dayjs | null): string => (value ? value.format("YYYY-MM-DD") : "");

/** Today as "YYYY-MM-DD" in the browser's local time (toISOString would use UTC and can be a day off). */
export const localIsoDate = (offsetDays = 0): string => dayjs().add(offsetDays, "day").format("YYYY-MM-DD");
