# CryoSwitchController
 
## Project structure
 
## Getting started
 
This repository holds the QP-CryoSwitchController compatible software.
 
 
## Installation
- Clone the repo
- Run: ```pip install -r requirements.txt```
- Browse the CryoSwitchController.py file for library implementation
 
 
## Library Usage
A basic implementation of the CryoSwitchController class can be done with the following functions:
- start()
 
        Input: None
        Default: None
        Enables the voltage rails, voltage converter and output channels
 
- set_output_voltage(Vout)
 
        Input: Desired output voltage (Vout)
        Default: 5V
        Sets the converter voltage to Vout. The output stage later utilizes the converter voltage to generate the positive/negative pulses.
 
- set_pulse_duration_ms(ms_duration)
 
        Input: Pulse width duration in milliseconds (ms_duration).
        Default: 15ms.
        Sets the output pulse (positive/negative) duration in milliseconds.
 
- connect(port, contact)
 
        Input: Corresponding port and contact to be connected. Port={A, B, C, D}, contact={1,...,6}
        Default: None.
        Connects the specified contact of the specified port (switch).
 
- disconnect(port, contact)
 
        Input: Corresponding port and contact to be disconnected. Port={A, B, C, D}, contact={1,...,6}
        Default: None.
        Disconnects the specified contact of the specified port (switch).
 
 
 
## Advanced functions
 
- enable_OCP()
 
        Input: None
        Default: None.
        Enables the overcurrent protection.
 
 
- set_OCP_mA(OCP_value)
 
        Input: Overcurrent protection trigger value (OCP_value).
        Default: 100mA.
        Sets the overcurrent protection to the specified value.
 
- enable_chopping()
 
        Input: None.
        Default: None.
        Enables the chopping function. When an overcurrent condition occurs, the controller will 'chop' the excess current instead of disabling the output. Please refer to the installation guide for further information.
 
- disable_chopping()
 
        Input: None.
        Default: None.
        Disables the chopping function. When an overcurrent condition occurs, the controller will disable the output voltage. Please refer to the installation guide for further information.


## Public API
These are the supported functions. Each one is described in `CryoSwitchController.py`, or with `help(Cryoswitch.connect)` in Python.
Everything else in that file is internal and may change without notice.

| Group | Functions |
|---|---|
| Setup and power | `start`, `standby`, `reset`, `reconnect`, `get_power_status`, `get_output_state` |
| Switching | `connect`, `disconnect`, `disconnect_all`, `smart_connect`, `get_switches_state`, `get_pulse_history`, `select_switch_model` |
| Pulse settings | `set_output_voltage`, `set_pulse_duration_ms`, `set_sampling_frequency_khz` |
| Overcurrent protection | `enable_OCP`, `set_OCP_mA`, `reset_OCP`, `get_OCP_status`, `enable_chopping`, `disable_chopping` |
| Measurements and diagnostics | `get_converter_voltage`, `get_bias_voltage`, `get_internal_temperature`, `get_HW_revision`, `test_internals` |
| Firmware update | `update_firmware` |
| Network settings | `set_ip`, `get_ip`, `set_sub_net_mask`, `get_sub_net_mask`, `set_gateway`, `get_gateway`, `set_eth_port`, `get_eth_port`, `get_active_network_config` |


## Firmware update
Needs an Ethernet connection and board firmware 5.2.0 or newer. Contact QphoX for older boards.
`flash()` (update over USB) has been removed.

```python
from CryoSwitchController import Cryoswitch

switch = Cryoswitch(IP='192.168.1.101')
switch.update_firmware('update.bin')   # or update_firmware() to select the file in a window
switch.start()                         # the board has rebooted: start it again before switching
```

The window and the GUI need extra packages: `pip install -r requirements-gui.txt`. In the GUI, use About > Update Firmware.
Do not switch or power off the board during the update. If it fails, call `start()` before switching again.
