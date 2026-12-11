"""Resta un offset de dB a los registros temporales de LxT XLSX y SV307 CSV.

Crea copias separadas conservando los nombres originales.
"""

import argparse
import math
import logging
import csv
import re

from pathlib import Path
from openpyxl import load_workbook
from datetime import datetime



def parse_arguments():

    parser = argparse.ArgumentParser(description="Acoustic measurement dB correction")

    parser.add_argument("--input",type=Path,required=True,help='Input file or measurement folder')
    parser.add_argument('--db',type=float,required=True,help='Value for sum or rest')
    parser.add_argument('--operation',choices=['add','substract'],required=True,help='Correction op')
    parser.add_argument('--output',type=Path,default=None,help='Output folder')

    return parser.parse_args()

def is_valid_datetime(value):

    datetime_formats = ["%Y-%m-%d %H:%M:%S","%d/%m/%Y %H:%M:%S"]

    for date_format in datetime_formats:

        try:
            datetime.strptime(value.strip(),date_format)
            return True
        except ValueError:
            continue

    return False


def detect_csv_type(file_path):

    with open(file_path,mode='r',encoding="utf-8-sig",errors='surrogateescape',newline='') as input_file:

        first_line = input_file.readline()
        headers = next(csv.reader([first_line]),[])

        headers = {header.strip() for header in headers}

        raspberry_columns = {"LA","LC","LZ","LAmax","LAmin","Timestamp","Filename","Unixtimestamp","id_micro"}

        if raspberry_columns.issubset(headers): return "raspberrry"

        input_file.seek(0)

        for line in input_file:

            if line.strip().upper() == "TIME HISTORY": return "sv307"

    raise ValueError(f"Unknown CSV format: {file_path}")

def calculate_offset(db,operation):

    if not math.isfinite(db) or db < 0:
        raise ValueError("The dB value must be finite and positive or zero")

    if operation == 'substract': return -db
    if operation == 'add': return db

    raise ValueError(f"Invalid operation")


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


def get_lx_sheet(workbook):

    if "Historia del tiempo" in workbook.sheetnames: return workbook['Historia del tiempo']
    elif 'Time History' in workbook.sheetnames: return workbook['Time History']
    else: raise ValueError(f"LxT measurement sheet not found")

def get_lx_acoustic_columns(sheet):

    acoustic_columns = []

    global_columns = {"LAeq","LAFmax","LAFmin"}

    for cell in sheet[1]:

        if not isinstance(cell.value,str): continue
        column_name = cell.value.strip()

        if column_name in global_columns or column_name.startswith("1/3 LZeq"): acoustic_columns.append(cell.column)

    if not acoustic_columns: raise ValueError(f"No acoustic columns found")

    return acoustic_columns


def correct_acoustic_value(value,offset):

    if value is None or isinstance(value,bool): return value

    try:
        
        if isinstance(value,str): numeric_value = float(value.replace(",","."))
        elif isinstance(value,(int,float)): numeric_value = float(value)
        else: return value

        if not math.isfinite(numeric_value): return value

        return numeric_value + offset

    except ValueError: 
        return value

def correct_lx(file_path,offset,output_path):

    workbook = load_workbook(file_path)

    try:

        sheet = get_lx_sheet(workbook)
        acoustic_columns = get_lx_acoustic_columns(sheet)
        corrected_values = 0

        for row in sheet.iter_rows(min_row=2):

            for column_index in acoustic_columns:

                cell = row[column_index - 1]

                if cell.data_type == 'f': continue

                original_value = cell.value
                corrected_value = correct_acoustic_value(original_value,offset)

                if corrected_value != original_value: 
                    cell.value = corrected_value
                    corrected_values += 1

        if file_path.resolve() == output_path.resolve(): raise ValueError(f"Cannot overwrite original file")

        if output_path.exists(): raise FileExistsError(output_path)

        workbook.save(output_path)

        return corrected_values
    finally:
        workbook.close()


def get_sv303_acoustic_columns(headers):

    acoustic_columns = []

    acoustic_prefixes = ("LAeq","LAFmax","LAFmin","LCeq","LZeq","RLAeq")

    for index,header in enumerate(headers):

        header = header.strip()

        if (header.startswith(acoustic_prefixes) and header.endswith("[dB]")):

            acoustic_columns.append(index)

    if not acoustic_columns: raise ValueError(f"No SV307 acoustic columns found")

    return acoustic_columns


def get_raspberry_acoustic_columns(headers):

    acoustic_column = []

    global_columns = {"LA","LC","LZ","LAmax","LAmin"}

    for index,header in enumerate(headers):

        column_name = header.strip()

        if (column_name in global_columns or re.fullmatch(r"\d+(?:\.\d+)?Hz",column_name)): acoustic_column.append(index)

    if not acoustic_column: raise ValueError(f"No Raspberry acoustic columns found")

    return acoustic_column

def correct_raspberry(file_path,offset,output_path):

    if file_path.resolve() == output_path.resolve(): raise ValueError(f"Cannot overwrite original file")
    if output_path.exists(): raise FileExistsError(output_path)

    corrected_values = 0
    created = False

    try:

        with open(file_path,mode="r",encoding="utf-8-sig",newline="") as input_file:

            reader = csv.reader(input_file)
            headers  =  next(reader)

            acoustic_columns = get_raspberry_acoustic_columns(headers)

            with(open(output_path,mode="x",encoding="utf-8",newline="")) as output_file:

                created = True
                writer = csv.writer(output_file)

                writer.writerow(headers)

                for row in reader: 
                    if len(row) != len(headers): raise ValueError(f"Incomplete Raspberry measurement row")

                    for column_index in acoustic_columns:

                        original_value = row[column_index]
                        corrected_value = correct_acoustic_value(original_value,offset)

                        if isinstance(corrected_value,(int,float)) and offset != 0:
                            row[column_index] = format(corrected_value,".12g")
                            corrected_values +=1

                    writer.writerow(row)

        if corrected_values == 0 and offset != 0: raise ValueError(f"No Raspberry acoustic values corrected")

        return corrected_values
    except Exception:

        if created: output_path.unlink()
        raise
                        
def correct_sv307(file_path,offset,output_path):

    if file_path.resolve() == output_path.resolve(): raise ValueError(f"Cannot overwrite original file")
    if output_path.exists(): raise FileExistsError(output_path)

    in_time_history = False
    acoustic_columns = None
    datetime_index = None
    corrected_values = 0

    with open(file_path,mode='r',encoding='utf-8',errors='surrogatescape',newline="") as input_file:

        lines = input_file.readlines()

    corrected_lines = []

    for line in lines:

        content = line.strip("\r\n")
        line_ending = line[len(content):]

        if content.strip() == 'TIME HISTORY':

            in_time_history = True
            acoustic_columns = None

            corrected_lines.append(line)
            continue

        elif content.strip() == "MEASUREMENT INFORMATION":
            
            in_time_history = False
        
        if not in_time_history:
            
            corrected_lines.append(line)
            continue

        fields = content.split(";")

        if acoustic_columns is None:
            headers = [field.strip() for field in fields]

            if "Time" in headers or "Date & Time" in headers:

                acoustic_columns = (get_sv303_acoustic_columns(headers))

                if "Time" in headers: datetime_index = headers.index("Time")
                else: datetime_index = headers.index("Date & Time")

            corrected_lines.append(line)
            continue

        if (len(fields) <= datetime_index or not is_valid_datetime(fields[datetime_index])):
            corrected_lines.append(line)
            continue

        if len(fields) <= max(acoustic_columns): raise ValueError(f"Incomplete SV307 measurement row")

        for column_index in acoustic_columns: 
            original_value = fields[column_index]
            corrected_value = correct_acoustic_value(original_value,offset)

            if isinstance(corrected_value,(int,float)):

                formatted_value = format(corrected_value,".12g")

                if "," in original_value: formatted_value = formatted_value.replace(".",",")
                if formatted_value != original_value:
                    fields[column_index] = formatted_value
                    corrected_values += 1

        corrected_line = ";".join(fields) + line_ending
        corrected_lines.append(corrected_line)


    if acoustic_columns is None or (corrected_values == 0 and offset != 0): raise ValueError(f"No SV307 acoustic values corrected")

    with open(output_path,mode="w",encoding="utf-8",errors='surrogateescape',newline="") as output_file:
        output_file.writelines(corrected_lines)

    return corrected_values

def main():

    args = parse_arguments()
    
    offset = calculate_offset(args.db,args.operation)
    files = get_measurement_files(args.input)
    
    output_folder = args.output or (args.input if args.input.is_dir() else args.input.parent) / f"corregidos_{offset:+g}dB"
    output_folder.mkdir(parents=True,exist_ok=True)

    print(f"Folder: {args.input}")
    print(f"Offset: {offset:+g} dB")
    print(f"Files found: {len(files)}")

    for file in files:
        
        print(f"File: {file.name}")

        output_path = output_folder / file.name
        extension = file.suffix.lower()

        if extension == '.xlsx': corrected_values = correct_lx(file,offset,output_path)
        elif extension == '.csv': 
            csv_type = detect_csv_type(file)

            if csv_type == 'raspberrry': corrected_values = correct_raspberry(file,offset,output_path)
            if csv_type == 'sv307': corrected_values = correct_sv307(file,offset,output_path)
            
        else: continue
        
        print(f"Processed: {file.name}")
        print(f"Corrected values: {corrected_values}")
        print(f"Saved to: {output_path}")


if __name__ == "__main__":
    main()