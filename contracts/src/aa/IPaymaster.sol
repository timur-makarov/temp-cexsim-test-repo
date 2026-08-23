// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./PackedUserOperation.sol";

enum PostOpMode {
    opSucceeded,
    opReverted,
    postOpReverted
}

interface IPaymaster {
    /**
     * @notice Payment validation: check if paymaster agrees to pay for the userOp.
     * @param userOp the user operation.
     * @param userOpHash hash of the user's operation data.
     * @param maxCost the maximum cost of this transaction.
     * @return context value to send to a postOp.
     * @return validationData signature and time-range validation data.
     */
    function validatePaymasterUserOp(
        PackedUserOperation calldata userOp,
        bytes32 userOpHash,
        uint256 maxCost
    ) external returns (bytes memory context, uint256 validationData);

    /**
     * @notice Post-operation handler.
     * @param mode enum with the outcome of the userOp execution.
     * @param context the context returned by validatePaymasterUserOp.
     * @param actualGasCost the actual gas cost of this userOp so far.
     * @param actualUserOpFeePerGas the actual fee per gas paid by the userOp.
     */
    function postOp(
        PostOpMode mode,
        bytes calldata context,
        uint256 actualGasCost,
        uint256 actualUserOpFeePerGas
    ) external;
}
