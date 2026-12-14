import argparse
import csv

from pathlib import Path
from datetime import datetime, timedelta
from openpyxl import load_workbook


def parse_arguments():

    parser = argparse.ArgumentParser(description='Correct measurement timestamps')
    
    parser.add_argument("--input",type=Path,required=True)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--hours",type=int,default=0)
    parser.add_argument("--minutes",type=int,default=0)
    parser.add_argument("--seconds",type=int,default=0)

    parser.add_argument("--operation",choices=['add','substract'],required=True)

    return parser.parse_args()


def calculate_offset(hours,minutes,seconds,operation):

    if any(value < 0 for value in (hours,minutes,seconds)): raise ValueError(f"Offset components must be non-negative")

    offset = timedelta(hours=hours,minutes=minutes,seconds=seconds)

    if operation == 'add': return offset
    elif operation == 'substract': return -offset

    raise ValueError(f"Unknown operation: {operation}")

def get_measurement_files(input_path):

    supported_extensions= {'.xlsx','.csv'}

    if input_path.is_file():

        if input_path.suffix.lowwer not in supported_extensions: raise ValueError(f"Unsupported file format")
        print(f"Files found in dir: {[input_path]}")
        return [input_path]

    elif input_path.is_dir():

        files = [file for file in input_path.iterdir() if file.is_file() and file.suffix.lower() in supported_extensions and not file.name.startswith("~$")]
        return sorted(files)

    else: raise FileNotFoundError(f"Input path does not exist: {input_path}")

def detect_csv_type(file_path):

    with open(file_path,mode='r',encoding="utf-8-sig",errors='surrogateescape',newline='') as input_file:

        first_line = input_file.readline()
        headers = next(csv.reader([first_line]),[])

        headers = {header.strip() for header in headers}

        raspberry_columns = {"LA","LC","LZ","LAmax","LAmin","Timestamp","Filename","Unixtimestamp","id_micro"}

        if raspberry_columns.issubset(headers): return "raspberry"

        input_file.seek(0)

        for line in input_file:

            if line.strip().upper() == "TIME HISTORY": return "sv307"

    raise ValueError(f"Unknown CSV format: {file_path}")

def correct_datetime_value(value,offset,date_format):

    if isinstance(value,datetime): return value + offset

    if isinstance(value,str):

        original_datetime = datetime.strptime(value,date_format)
        corrected_datetime = original_datetime + offset

        return corrected_datetime.strftime(date_format)

    raise TypeError(f"Unsupported datetime value: {value}")

def correct_unix_timestamp(value,offset):

    original_timestamp = int(value)
    offset_seconds = int(offset.total_seconds())
    corrected_timestamp = original_timestamp + offset_seconds

    return corrected_timestamp

def correct_raspberry(file_path,offset,output_path):

    if file_path.resolve() == output_path.resolve(): raise ValueError(f"Cannot overwrite original file. Input and output folders must be different.")

    if output_path.exists(): raise FileExistsError(output_path)

    corrected_rows = 0
    created = 0

    try:

        with open(file_path,mode='r',ecoding='utf-8-sig',newline="") as input_file:

            reader = csv.reader(input_file)
            headers = next(reader)
            timestamp_index = headers.index("Timestamp")
            unix_index = headers.index("Timestamp")

            with open(output_path,mode='x',encoding='utf-8',newline="" ) as output_file:

                created = True

                writer = csv.writer(output_file)
                writer.writerow(headers)

                for row in headers:

                    if len(row) != len(headers): raise ValueError(f"Incomplete Raspberry measurement row: {reader.line_num}")

                    row[timestamp_index] = correct_datetime_value(row[timestamp_index],offset,"%Y-%m-%d %H:%M:%S")
                    row[unix_index] = correct_unix_timestamp(row[unix_index],offset)

                    writer.writerow(row)
                    corrected_rows += 1

            return corrected_rows

    except Exception:

        if created: output_path.unlink()
        raise

def correct_text_timestamp(value,offset):

    datetime_formats = ["%Y-%m-%d %H:%M:%S","%d/%m/%Y %H:%M:%S"]

    for date_format in datetime_formats:

        try:
            return correct_datetime_value(value.strip(),offset,date_format)
        except ValueError():
            continue

    raise ValueError(f"Unknown SV307 datetime format: {value}")

def correct_sv307(file_path,offset,output_path):

    if file_path.resolve() == output_path.resolve(): raise ValueError(f"Cannot overwrite original file")
    if output_path.exists(): raise FileExistsError(output_path)

    in_time_history = False
    datetime_index = None
    corrected_rows = 0
    created = False

    try:

        with open(file_path,mode='r',encoding='utf-8',errors="surrogateescape",newline="") as input_file:
            with open(output_path,mode='x',encoding='utf-8',errors='surrogateescape',newline="") as output_file:

                created = True

                for line_number, line in enumerate(input_file,start=1):

                    content = line.rstrip("\r\n")
                    line_ending = line[len(content):]

                    section = content.strip().lstrip("\ufeff").upper()

                    if section == "TIME HISTORY":

                        in_time_history = True
                        datetime_index = None

                        output_file.write(line)
                        continue

                    elif section == "MEASUREMENT INFORMATION":

                        in_time_history = False

                    if not in_time_history: 
                        output_file.write(line)
                        continue

                    fields = content.split(";")

                    if datetime_index is None:

                        headers = [field.strip().lower() for field in fields]

                        if "date & time" in headers: datetime_index = headers.index("date & time")
                        elif "time" in headers: datetime_index = headers.index("time")

                        output_file.write(line)
                        continue

                    if not any(field.strip() for field in fields):
                        output_file.write(line)
                        continue

                    if len(fields) <= datetime_index: raise ValueError(f"Incomplete SV307 row: {line_number}")

                    fields[datetime_index] = correct_sv307_timestamp(fields[datetime_index],offset)

                    corrected_line = ";".join(fields) + line_ending

                    output_file.write(corrected_line)
                    corrected_rows += 1

                    if corrected_rows == 0: raise ValueError(f"No SV307 timestamps corrected")

        return corrected_rows

    except Exception:

        if created: output_path.unlink()
        raise


def get_lx_sheet(workbook):

    if "Historia del tiempo" in workbook.sheetnames: return workbook['Historia del tiempo']
    elif 'Time History' in workbook.sheetnames: return workbook['Time History']
    else: raise ValueError(f"LxT measurement sheet not found")


def get_lx_datetime_column(sheet):

    for cell in sheet[1]:

        if isinstance(cell.value,str):
            header = cell.value.strip().lower()

            if header in {"date","fecha"}: return cell.column

    raise ValueError(f"LxT datetime column not found")

def correct_lx(file_path,offset,output_path):

    if file_path.resolve() == output_path.resolve(): raise ValueError(f"Cannot overwrite original file")
    if output_path.exists(): raise FileExistsError(output_path)

    corrected_rows = 0
    created = False

    workbook = load_workbook(file_path)

    try:

        sheet = get_lx_sheet(workbook)
        datetime_column = get_lx_datetime_column(sheet)

        for row in sheet.iter_rows(min_row = 2,min_col = datetime_column,max_col=datetime_column):

            cell = row[0]
            original_value = cell.value

            if original_value is None: continue

            if isinstance(original_value,datetime): cell.value = original_value + offset
            elif isinstance(original_value,str):
                cell.value = correct_text_timestamp(original_value,offset)
            else: raise TypeError(f"Unsupported LxT datetime value at {cell.coordinate}: {original_value}")

            corrected_rows += 1

        if corrected_rows == 0: raise ValueError(f"No LxT Timestamps corrected")

        with open(output_path,mode="xb") as output_file:

            created = True

            workbook.save(output_file)

        return corrected_rows

    except Exception:

        if created: output_path.unlink()
        raise

    finally:

        workbook.close()

def correct_raspberry(file_path,offset,output_path):

    if file_path.resolve() == output_path.resolve(): raise ValueError(f"Cannot overwrite original file")
    if output_path.exists(): raise FileNotFoundError(output_path)

    corrected_rows = 0
    created = False

    try:

        with open(file_path,mode="r",encoding='utf-8-sig',newline="") as input_file:

            reader = csv.reader(input_file)
            headers = next(reader)

            timestamp_index = headers.index("Timestamp")
            unix_index = headers.index("Unixtimestamp")

            with open(output_path,mode='x',encoding='utf-8',newline="") as output_file:

                created = True

                writer = csv.writer(output_file)
                writer.writerow(headers)

                for row in reader:

                    if len(row) != len(headers): raise ValueError(f"Incomplete Raspberry measurement row: {reader.line_num}" )

                    row[timestamp_index] = correct_datetime_value(row[timestamp_index],offset,"%Y-%m-%d %H:%M:%S")
                    row[unix_index] = correct_unix_timestamp(row[unix_index],offset)

                    writer.writerow(row)

                    corrected_rows += 1

                if corrected_rows == 0: raise ValueError(f"No Raspberry timestamps corrected")

        return corrected_rows

    except Exception:

        if created: output_path.unlink()
        raise


def main():

    args = parse_arguments()

    offset = calculate_offset(args.hours,args.minutes,args.seconds,args.operation)

    offset_seconds = int(offset.total_seconds())
    files = get_measurement_files(args.input)

    if not files: raise ValueError(f"No compatible measurement files found")

    base_folder = (args.input if args.input.is_dir() else args.input.parent)
    output_folder = args.output or (base_folder / f"corregidos_horario_{offset_seconds:+d}s")

    output_folder.mkdir(parents=True,exist_ok = True)
    print(f"Input {args.input}")
    print(f"Output: {output_folder}")
    print(f"Offset: {offset_seconds:+d} seconds")
    print(f"Files found: {len(files)}")

    total_corrected_rows = 0

    for file in files:

        print(f"File: {file.name}")

        output_path = output_folder / file.name
        extension = file.suffix.lower()

        if extension == ".xlsx": corrected_rows = correct_lx(file,offset,output_path)
        elif extension == '.csv': 
            
            csv_type = detect_csv_type(file)

            if csv_type == "raspberry": corrected_rows = correct_raspberry(file,offset,output_path)
            elif csv_type == "sv307": corrected_rows = correct_sv307(file,offset,output_path)
            else: raise ValueError(f"Unknown CSV type: {csv_type}")

        else:
            continue

        total_corrected_rows += corrected_rows

        print(f"Processed: {file.name}")
        print(f"Corrected rows: {corrected_rows}")
        print(f"Saved to: {output_path}")

    
    print(f"\nTotal corrected rows: {total_corrected_rows}")

if __name__ == "__main__":
    main()




