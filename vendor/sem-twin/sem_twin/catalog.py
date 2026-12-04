"""
The SmartSEM Remote API as the twin offers it: return codes, analogue parameters (AP_*), digital parameters /
states (DP_*) and commands (CMD_*).

On the microscope PC the API is the COM / ActiveX control  CZ.EMApiCtrl.1  (CZEMApi.ocx, installed with the SmartSEM
Remote API).  From Python:

    import win32com.client
    sem = win32com.client.Dispatch("CZ.EMApiCtrl.1")
    sem.InitialiseRemoting()            # 0 = connected
    sem.Get("AP_MAG", 0)                # -> (0, 1000.0)    (return code, value)
    sem.Set("AP_WD", VARIANT(pythoncom.VT_R4, 0.005))  # -> (0, ...)
    sem.Execute("CMD_AUTO_FOCUS_FINE")  # -> 0

`verified` marks names that are used against real ZEISS microscopes in published open-source code (SBEMimage,
src/sem/SEM_SmartSEM.py).  The other names follow SmartSEM's naming scheme but are NOT confirmed here: check them in
the SmartSEM API Test application / the parameter list of your SmartSEM version and correct them in this file.
"""

# ---------------------------------------------------------------------------------------------- return codes
# 0 is success for every call (verified).  The non-zero codes are the twin's; the numbering follows the EM API
# headers as far as known - CHECK against your SmartSEM Remote API manual before relying on specific numbers.
OK = 0
API_E_GET_TRANSLATE_FAIL = 1000      # unknown parameter name
API_E_GET_AP_FAIL = 1001
API_E_GET_DP_FAIL = 1002
API_E_SET_TRANSLATE_FAIL = 1004
API_E_SET_STATE_FAIL = 1005          # value not accepted in the current state (e.g. stage busy, EHT off)
API_E_SET_FLOAT_FAIL = 1006
API_E_SET_FLOAT_LIMIT_LOW = 1007
API_E_SET_FLOAT_LIMIT_HIGH = 1008
API_E_SET_BAD_VALUE = 1009
API_E_SET_BAD_PARAMETER = 1010       # read-only parameter
API_E_EXEC_TRANSLATE_FAIL = 1011     # unknown command
API_E_EXEC_CMD_FAIL = 1012
API_E_GRAB_FAIL = 1016
API_E_NOT_INITIALISED = 1019
API_E_ALREADY_INIT = 1020

ERROR_TEXT = {
    OK: "OK",
    API_E_GET_TRANSLATE_FAIL: "Get: parameter name not known",
    API_E_GET_AP_FAIL: "Get: analogue parameter could not be read",
    API_E_GET_DP_FAIL: "Get: digital parameter could not be read",
    API_E_SET_TRANSLATE_FAIL: "Set: parameter name not known",
    API_E_SET_STATE_FAIL: "Set: not possible in the current state",
    API_E_SET_FLOAT_FAIL: "Set: value is not a number",
    API_E_SET_FLOAT_LIMIT_LOW: "Set: value below the lower limit",
    API_E_SET_FLOAT_LIMIT_HIGH: "Set: value above the upper limit",
    API_E_SET_BAD_VALUE: "Set: value not allowed",
    API_E_SET_BAD_PARAMETER: "Set: parameter is read-only",
    API_E_EXEC_TRANSLATE_FAIL: "Execute: command not known",
    API_E_EXEC_CMD_FAIL: "Execute: command failed",
    API_E_GRAB_FAIL: "Grab failed",
    API_E_NOT_INITIALISED: "InitialiseRemoting was not called",
    API_E_ALREADY_INIT: "Already initialised",
}


class ApiError(Exception):
    def __init__(self, code, text=None):
        super().__init__(text or ERROR_TEXT.get(code, "error %d" % code))
        self.code = code


# ---------------------------------------------------------------------------------------------- parameters
# name: (unit, read_only, verified, description)
AP = {
    "AP_MAG":               ("x", False, True, "magnification (Set takes a string or number)"),
    "AP_WD":                ("m", False, True, "working distance = focus"),
    "AP_MANUALKV":          ("V", False, True, "EHT target"),
    "AP_ACTUALKV":          ("V", True, False, "EHT read-back (ramps after CMD_BEAM_ON)"),
    "AP_IPROBE":            ("A", False, True, "probe current"),
    "AP_APERTURESIZE":      ("m", True, True, "size of the selected aperture"),
    "AP_STIG_X":            ("%", False, True, "stigmator X"),
    "AP_STIG_Y":            ("%", False, True, "stigmator Y"),
    "AP_SCANROTATION":      ("deg", False, True, "scan rotation (active with DP_SCAN_ROT = 1)"),
    "AP_CHAMBER_PRESSURE":  ("mbar", True, True, "chamber pressure"),
    "AP_HP_TARGET":         ("Pa", False, True, "variable-pressure target (NanoVP option)"),
    "AP_CC_PRESSURE":       ("%", False, True, "focal charge compensation level"),
    "AP_PIXEL_SIZE":        ("m", True, False, "pixel size of the current store resolution"),
    "AP_WIDTH":             ("m", True, False, "field width"),
    "AP_BRIGHTNESS":        ("%", False, False, "detector brightness"),
    "AP_CONTRAST":          ("%", False, False, "detector contrast"),
    "AP_BEAMSHIFT_X":       ("%", False, False, "beam shift X (+-100 % = +-10 um at the specimen)"),
    "AP_BEAMSHIFT_Y":       ("%", False, False, "beam shift Y"),
    "AP_APERTURE_ALIGN_X":  ("%", False, False, "aperture alignment X"),
    "AP_APERTURE_ALIGN_Y":  ("%", False, False, "aperture alignment Y"),
    "AP_STIG_ALIGN_X":      ("%", False, False, "stigmator centring X (image must not move when the stigmator changes)"),
    "AP_STIG_ALIGN_Y":      ("%", False, False, "stigmator centring Y"),
    "AP_STAGE_AT_X":        ("m", True, False, "stage X"),
    "AP_STAGE_AT_Y":        ("m", True, False, "stage Y"),
    "AP_STAGE_AT_Z":        ("m", True, False, "stage Z"),
    "AP_STAGE_AT_T":        ("deg", True, False, "stage tilt"),
    "AP_STAGE_AT_R":        ("deg", True, False, "stage rotation"),
    "AP_STAGE_AT_M":        ("m", True, False, "stage M"),
    "AP_FRAME_TIME":        ("s", True, False, "frame time at the current scan rate and store resolution"),
    "AP_PIXEL_DWELL":       ("s", True, False, "pixel dwell time (twin name)"),
    "AP_PROBE_SIZE":        ("m", True, False, "probe diameter (twin model, not on SmartSEM)"),
    # emtwin column (column_model: emtwin): twin only, not on SmartSEM
    "AP_TWIN_CONDENSER":    ("", False, False, "condenser excitation (1.0 = 20 mT at 30 kV); Set fixes it, AP_IPROBE "
                                               "then reads the current it gives; Set AP_IPROBE to follow the current again"),
    "AP_TWIN_ALPHA":        ("rad", True, False, "convergence semi-angle at the specimen (emtwin)"),
    "AP_TWIN_CS":           ("m", True, False, "spherical aberration of the probe (emtwin)"),
    "AP_TWIN_CC":           ("m", True, False, "chromatic aberration of the probe (emtwin)"),
    "AP_TWIN_SOURCE_IMAGE": ("m", True, False, "geometric source image (FWHM) at the specimen (emtwin)"),
}

# name: (values or None for integers, read_only, verified, description)
DP = {
    "DP_RUNUPSTATE":     (["EHT Off", "Running Up", "Beam On"], True, True, "gun / EHT state"),
    "DP_VACUUM":         (["Vented", "Pumping", "Vac OK"], True, False, "chamber vacuum"),
    "DP_VAC_MODE":       (["High vacuum", "Variable pressure"], True, True, "vacuum mode"),
    "DP_VP_SYSTEM":      (["Yes", "No"], True, True, "variable-pressure system fitted"),
    "DP_CAPCC_FITTED":   (["Yes", "No"], True, True, "focal charge compensation fitted"),
    "DP_CC_STATUS":      (["Off", "On"], True, True, "charge compensation needle"),
    "DP_HIGH_CURRENT":   (["Off", "On"], False, True, "high-current mode"),
    "DP_APERTURE":       (None, False, True, "aperture index (0..)"),
    "DP_IMAGE_STORE":    (None, False, True, "store resolution: Set an index, Get returns 'W*H'"),
    "DP_FREEZE_ON":      (["Command", "End Line", "End Frame"], False, True,
                          "when CMD_FREEZE_ALL freezes (Set 0 = immediately, 2 = at end of frame)"),
    "DP_FROZEN":         (["Live", "Frozen"], True, True, "scan frozen"),
    "DP_SCANRATE":       (None, True, True, "scan rate 0..15 (set with CMD_SCANRATEn)"),
    "DP_SCAN_ROT":       (["Off", "On"], False, True, "scan rotation on"),
    "DP_BEAM_BLANKING":  (["Off", "On"], False, True, "beam blanked"),
    "DP_BEAM_BLANKED":   (["No", "Yes"], False, True, "slow beam blanker (CMD_UNFREEZE_ALL sets it to No)"),
    "DP_COLUMN_CHAMBER_VALVE": (["Closed", "Open"], False, False, "gun valve (column chamber valve) between gun/column "
                                                                 "and chamber; the beam reaches the specimen only when Open"),
    "DP_EXT_SCAN_CONTROL": (["Off", "On"], False, True, "the scan comes from the external scan input"),
    "DP_EXT_SCAN_SELECT": (["Ext 0", "Ext 1", "Ext 2", "Ext 3"], False, True, "external scan input; the NI card is on Ext 1"),
    "DP_AUTO_FUNCTION":  (["Off", "Focus", "Stig", "Focus+Stig"], True, True, "running auto function"),
    "DP_AUTO_FN_STATUS": (["Idle", "Busy"], True, True, "auto function status"),
    "DP_STAGE_IS":       (["Idle", "Busy"], True, True, "stage moving"),
    "DP_DETECTOR_TYPE":  (None, False, False, "detector of the image (InLens, SE2, ESB, AsB, STEM); Set a name or index"),
    "DP_DETECTOR_CHANNEL": (None, True, False, "channel A"),
    "DP_TWIN_COLUMN_MODEL": (["emtwin", "first-order"], False, False, "column model of the twin (twin only); Set switches it"),
}

CMD = {
    "CMD_BEAM_ON": (True, "EHT on (runs up to AP_MANUALKV)"),
    "CMD_EHT_OFF": (True, "EHT off"),
    "CMD_GOTO_HV": (True, "high vacuum mode"),
    "CMD_GOTO_VP": (True, "variable pressure mode (NanoVP)"),
    "CMD_CC_IN": (True, "charge compensation needle in"),
    "CMD_CC_OUT": (True, "charge compensation needle out"),
    "CMD_MODE_NORMAL": (True, "normal scan mode"),
    "CMD_UNFREEZE_ALL": (True, "start scanning"),
    "CMD_FREEZE_ALL": (True, "freeze (now or at the end of frame, see DP_FREEZE_ON)"),
    "CMD_AUTO_FOCUS_FINE": (True, "auto focus, fine"),
    "CMD_AUTO_FOCUS_COARSE": (False, "auto focus, coarse range"),
    "CMD_AUTO_STIG": (True, "auto stigmation"),
    "CMD_FOCUS_STIG": (True, "auto focus and stigmation"),
    "CMD_ABORT_AUTO": (False, "abort the running auto function"),
    "CMD_PUMP": (False, "pump the chamber"),
    "CMD_VENT": (False, "vent the chamber"),
    "CMD_STAGE_ABORT": (False, "stop the stage"),
}
CMD.update({"CMD_SCANRATE%d" % i: (True, "scan rate %d" % i) for i in range(16)})

PUBLIC_METHODS = ["InitialiseRemoting", "ClosingControl", "Get", "Set", "Execute", "Grab", "GetStagePosition",
                  "MoveStage", "GetLimits", "GetState", "SetState", "GetValue", "SetValue"]


def describe():
    """Table of everything the twin offers (python -m sem_twin.catalog)."""
    rows = []
    for n, (u, ro, v, d) in sorted(AP.items()):
        rows.append((n, u, "r" if ro else "rw", "yes" if v else "-", d))
    for n, (vals, ro, v, d) in sorted(DP.items()):
        rows.append((n, "/".join(vals) if vals else "int/str", "r" if ro else "rw", "yes" if v else "-", d))
    for n, (v, d) in sorted(CMD.items()):
        rows.append((n, "", "exec", "yes" if v else "-", d))
    return rows


if __name__ == "__main__":
    for r in describe():
        print("%-22s %-34s %-5s %-4s %s" % r)
