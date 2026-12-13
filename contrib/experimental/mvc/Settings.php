<?php
namespace OPNsense\AdaptiveSQM;

use OPNsense\Base\BaseModel;

// Experimental candidate, not in the deployed UI manifest.
// Python migration verification also checks canonical IPv4 targets and
// cross-field bounds. Native model validation and source cutover must be
// exercised on a test appliance before deployment.
class Settings extends BaseModel
{
}
